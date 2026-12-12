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

Streaming (CR-05 / Phase 8): /query/stream delegates entirely to
stream_query() in app.query.streaming which yields the full Blueprint
2.4 SSE event stream: retrieval_context, token, hallucination_check,
complete, [DONE]. No hardcoded values, no placeholder data.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.query.service import process_query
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
    # Blueprint 2.4: the body carries optional {date_from, date_to,
    # source_type} filters. They used to be accepted and dropped here.
    filters = body.filters.model_dump(exclude_none=True) if body.filters else None
    result = await process_query(body.question, filters=filters)

    # Handle both hybrid retrieval result and agent pipeline result
    citations: list[Citation] = []

    if result.get("formatted_output") is not None:
        # Agent pipeline result (Phase 8). process_query_agent_pipeline
        # always builds this from retrieved nodes, so agents_used here is
        # the coordinator plus the specialists that ran - never
        # "retrieval-phase7", which belongs to the hybrid path below.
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
        # Hybrid path only: the agent path never reaches this branch.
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
    date_from: str | None = Query(None, description="date_from filter"),
    date_to: str | None = Query(None, description="date_to filter"),
    source_type: str | None = Query(None, description="source_type filter"),
) -> StreamingResponse:
    """Server-Sent Events token stream for a query.

    Blueprint 2.4 events in order:
      - retrieval_context: when context is available
      - token: each generated token
      - hallucination_check: guard result
      - complete: {answer, citations, confidence, confidence_breakdown, agents_used}
      - error: on failure

    The response is NOT Envelope-wrapped — raw SSE per Blueprint 2.4.

    Rate limit: 30/min (Blueprint 2.4).
    """
    from app.query.streaming import stream_query

    filters: dict[str, str | None] | None = None
    if date_from:
        filters = filters or {}
        filters["date_from"] = date_from
    if date_to:
        filters = filters or {}
        filters["date_to"] = date_to
    if source_type:
        filters = filters or {}
        filters["source_type"] = source_type

    return StreamingResponse(
        stream_query(question, filters=filters),
        media_type="text/event-stream",
    )
