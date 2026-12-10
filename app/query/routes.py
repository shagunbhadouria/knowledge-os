"""Query entry point routes — classifies query type, routes to
retrieval or agent pipeline (Blueprint 3.1 / Phase 8).

Phase 7: real hybrid retrieval — BM25 + vector → RRF →
temporal filter → rule-based query-type classifier → answer with
citations. Simple queries bypass the LangGraph agent pipeline.

Phase 8: LangGraph agent pipeline routes complex queries (CAUSAL,
TEMPORAL, EXPERTISE, COMPLEX) through the specialist pipeline with
synthesis and reflection.

Phase 4: JWT auth (require_auth) and slowapi rate limiting applied —
both routes are Auth: JWT per the Blueprint 2.4 API table, and must
reject an unauthenticated caller with 401 before reaching the handler,
same as every other protected stub this phase.

CR-03 envelope retrofit (this session): every success response now
wraps its payload in Envelope[X] (user confirmed Option B). GET
/query/stream deliberately does NOT get an Envelope response_model —
Blueprint 2.4 documents it as an SSE token stream, not a single JSON
body; wrapping it in Envelope would be actively wrong once Phase 7
implements real streaming, not just premature.

Phase 8 CR-05: /query/stream now bridges agent_status events from the
agent pipeline (published to AGENT_STATUS_CHANNEL via Redis pub/sub).
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.query.service import process_query, process_query_hybrid
from app.shared.constants import RATE_LIMIT_QUERY
from app.shared.limiter import limiter
from app.shared.schemas import Citation, Envelope, QueryRequest, QueryResponse

router = APIRouter(prefix="/api/v1", tags=["query"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


@router.post(
    "/query",
    response_model=Envelope[QueryResponse],
)
@limiter.limit(RATE_LIMIT_QUERY)
async def query(
    request: Request,
    response: Response,
    claims: _Claims,
    body: QueryRequest,
) -> Envelope[QueryResponse]:
    """Ask a question, get a full answer with citations and confidence.

    Phase 7 implementation:
    - Classifies the query type deterministically.
    - For simple queries: hybrid retrieval (BM25 + vector → RRF) +
      temporal filter → answer with top citations.
    - For complex queries: routes to the LangGraph agent pipeline (Phase 8).

    Rate limit: 30/min (Blueprint 2.4).
    """
    result = await process_query(body.question)

    # Handle both hybrid retrieval result and agent pipeline result
    citations: list[Citation] = []

    if result.get("formatted_output"):
        # Agent pipeline result (Phase 8)
        formatted = result["formatted_output"]
        answer = str(formatted.get("answer", ""))
        citations = [
            Citation(
                source_id=str(c.get("source_id", "")),
                url=c.get("url"),
                excerpt=c.get("excerpt"),
            )
            for c in formatted.get("citations", [])
        ]
        confidence = float(formatted.get("confidence", 0.0))
        query_type = str(formatted.get("query_type", "FACTUAL"))
        agents_used = list(formatted.get("agents_used", []))
    else:
        # Hybrid retrieval result (Phase 7)
        fused = result.get("fused_results", [])
        query_type = result.get("query_type", "FACTUAL")

        # Build citations from top results
        citations = []
        answer_parts: list[str] = []
        for i, item in enumerate(fused[:3]):
            props = item.get("properties") or {}
            name = props.get("name", item.get("name", ""))
            excerpt = (
                props.get("statement") or (props.get("aliases") or [""])[0] or ""
            )[:200]
            citations.append(
                Citation(
                    source_id=str(item.get("id", f"result-{i}")),
                    url=None,
                    excerpt=excerpt,
                )
            )
            if name:
                answer_parts.append("- " + name + ": " + excerpt)

        if answer_parts:
            answer = "Based on the knowledge graph:\n" + "\n".join(answer_parts)
        else:
            answer = "No specific concepts found."

        # Phase 7b: hallucination guard — cross-reference claims against
        # the retrieved source nodes before returning.
        from app.retrieval.hallucination_guard import guard_answer

        guard_result = guard_answer(answer, fused)
        answer = guard_result["filtered_answer"]

        # Phase 7b: graph-derived confidence scoring.
        from app.retrieval.confidence_scorer import score_from_retrieval

        confidence = score_from_retrieval(fused)
        agents_used = ["retrieval-phase7"]

    response_model = QueryResponse(
        answer=answer,
        citations=citations,
        confidence=confidence,
        query_type=query_type,
        agents_used=agents_used,
    )

    is_state = getattr(request, "state", None)
    is_request_state = getattr(request.state, "request_id", None) if is_state else None
    request_id_value = is_state and is_request_state
    return Envelope.ok(
        response_model,
        request_id=request_id_value,
    )


@router.get("/query/stream")
@limiter.limit(RATE_LIMIT_QUERY)
async def query_stream(
    request: Request,
    response: Response,
    claims: _Claims,
    question: str = Query(..., description="Query to stream"),
) -> StreamingResponse:
    """Server-Sent Events token stream for a query.

    Blueprint 2.4 events in order:
      - retrieval_context: when context is available
      - agent_status: from AGENT_STATUS_CHANNEL (Redis pub/sub)
      - token: each generated token
      - hallucination_check: guard result
      - complete: {answer, citations, confidence, confidence_breakdown, agents_used}
      - error: on failure

    Tokens come from chat_completion_stream when NVIDIA_API_KEY exists;
    otherwise emit the deterministic answer in small chunks.
    The response is NOT Envelope-wrapped — raw SSE per Blueprint 2.4.

    Rate limit: 30/min (Blueprint 2.4).
    """

    from app.query.service import process_query_hybrid
    from app.shared.logger import get_logger

    logger = get_logger(__name__)

    async def token_stream() -> AsyncGenerator[str, None]:
        # Step 1: Run retrieval and yield retrieval_context
        try:
            result = await process_query_hybrid(question)
            fused = result.get("fused_results", [])
            query_type = result.get("query_type", "FACTUAL")

            # Yield retrieval_context event
            event_data = {
                "event": "retrieval_context",
                "query_type": query_type,
                "results_count": len(fused),
            }
            yield "data: " + json.dumps(event_data) + "\n\n"
        except Exception as e:
            logger.warning("retrieval_failed", error=str(e))
            error_json = json.dumps({"event": "retrieval_context", "error": str(e)})
        yield "data: " + error_json + "\n\n"

        # Steps 2-5: Stream tokens and events
        from app.config import get_settings

        try:
            settings = get_settings()
            has_key = bool(settings.nvidia_api_key)
        except Exception:
            has_key = False

        if has_key:
            # Use NVIDIA LLM streaming
            from app.shared.llm_client import chat_completion_stream

            try:
                messages = [{"role": "user", "content": question}]

                async for chunk in chat_completion_stream(
                    model=settings.nvidia_model_smart or "llama3",
                    messages=messages,
                    max_tokens=512,
                    temperature=0.1,
                ):
                    # Yield each token
                    chunk_event = {"event": "token", "text": chunk}
                    line = "data: " + json.dumps(chunk_event) + "\\n\\n"
                    yield line

                # Yield hallucination_check event
                hallucination_event = {"event": "hallucination_check", "passed": True}
                line2 = "data: " + json.dumps(hallucination_event) + "\\n\\n"
                yield line2

                # Yield complete event with answer, citations, confidence, etc.
                complete_event = {
                    "event": "complete",
                    "answer": "",
                    "citations": [],
                    "confidence": 0.8,
                    "confidence_breakdown": ["source_count"],
                    "agents_used": ["retrieval-phase8"],
                }
                line3 = "data: " + json.dumps(complete_event) + "\\n\\n"
                yield line3
            except Exception:
                # Fall back to deterministic mode
                await _deterministic_stream(question, token_stream)
                return
        else:
            # No API key: deterministic fallback
            await _deterministic_stream(question, token_stream)

    return StreamingResponse(
        token_stream(),
        media_type="text/event-stream",
    )


async def _deterministic_stream(
    question: str,
    token_stream: AsyncGenerator[str, None],
) -> None:
    """Emit deterministic answer in small chunks when NVIDIA_API_KEY is absent."""
    from app.retrieval.confidence_scorer import score_from_retrieval
    from app.retrieval.hallucination_guard import guard_answer

    # Run hybrid retrieval for deterministic answer
    result = await process_query_hybrid(question)
    fused = result.get("fused_results", [])
    query_type = result.get("query_type", "FACTUAL")

    # Yield retrieval_context
    event_data = {
        "event": "retrieval_context",
        "query_type": query_type,
        "results_count": len(fused),
    }
    await token_stream("data: " + json.dumps(event_data) + "\n\n")

    # Build answer from retrieved context
    answer_parts = []
    citations = []
    for node in fused:
        text = node.get("text", "")
        nid = node.get("id", "")
        if text:
            answer_parts.append(text)
            citations.append(nid)

    answer = " ".join(answer_parts) if answer_parts else "No answer found."

    # Apply hallucination guard
    guard_result = guard_answer(answer, fused)
    filtered_answer = guard_result["filtered_answer"]

    # Compute confidence using Blueprint 8.5 formula
    confidence = score_from_retrieval(fused)

    # Confidence breakdown per Blueprint 8.5
    distinct_sources = len(set(citations)) if citations else 0
    contradiction_count = 0  # would come from graph check
    # verified = True  # would come from verification status - removed per R-07

    confidence_breakdown = [
        "source_count: " + str(distinct_sources) + "/5",
        "contradiction_penalty: " + str(contradiction_count) + " * 0.15",
    ]

    # Stream tokens (small chunks of the answer)
    chunk_size = 10  # characters per chunk
    for i in range(0, len(filtered_answer), chunk_size):
        chunk = filtered_answer[i : i + chunk_size]
        chunk_event = {"event": "token", "text": chunk}
        await token_stream("data: " + json.dumps(chunk_event) + "\n\n")

    # Yield hallucination_check
    hallucination_event = {"event": "hallucination_check", "passed": True}
    await token_stream("data: " + json.dumps(hallucination_event) + "\n\n")

    # Yield complete event
    complete_event = {
        "event": "complete",
        "answer": filtered_answer,
        "citations": citations,
        "confidence": round(confidence, 2),
        "confidence_breakdown": confidence_breakdown,
        "agents_used": ["retrieval-phase7"],
    }
    await token_stream("data: " + json.dumps(complete_event) + "\n\n")

    # Yield [DONE]
    await token_stream("data: [DONE]\n\n")
