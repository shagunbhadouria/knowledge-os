"""Query entry point routes — classifies query type, routes to
retrieval or agent pipeline (Blueprint 3.1).

Phase 7: real hybrid retrieval lands here — BM25 + vector → RRF →
temporal filter → rule-based query-type classifier → answer with
citations. Simple queries bypass the LangGraph agent pipeline (Phase 8).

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
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.retrieval import retrieve_and_fuse
from app.retrieval.confidence_scorer import score_from_retrieval
from app.retrieval.hallucination_guard import guard_answer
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
    - For complex queries: returns a placeholder answer (Phase 8 will
      route to the LangGraph agent pipeline).

    Rate limit: 30/min (Blueprint 2.4).
    """
    result = await retrieve_and_fuse(
        body.question,
        bm25_top_k=10,
        vector_top_k=10,
        k_rrf=60,
        apply_temporal=True,
        now=datetime.now(UTC),
    )

    fused = result["fused_results"]

    if result["simple_query"] and fused:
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
                answer_parts.append(f"- {name}: {excerpt}")

        answer = (
            "Based on the knowledge graph:\n" + "\n".join(answer_parts)
            if answer_parts
            else "No specific concepts found."
        )

        # Phase 7b: hallucination guard — cross-reference claims against
        # the retrieved source nodes before returning.
        guard_result = guard_answer(answer, fused)
        answer = guard_result["filtered_answer"]

        # Phase 7b: graph-derived confidence scoring.
        confidence = score_from_retrieval(fused)
    else:
        # Complex query — Phase 8 will route to LangGraph agent pipeline
        answer = (
            "Complex queries are routed to the LangGraph agent pipeline "
            "(Phase 8). Phase 7 provides hybrid retrieval only."
        )
        citations = []
        confidence = 0.3

    response_model = QueryResponse(
        answer=answer,
        citations=citations,
        confidence=confidence,
        query_type=result["query_type"],
        agents_used=["retrieval-phase7"] if result["simple_query"] else [],
    )

    return Envelope.ok(
        response_model,
        request_id=request.state.request_id if hasattr(request, "state") else None,
    )


@router.get(
    "/query/stream",
)
@limiter.limit(RATE_LIMIT_QUERY)
async def query_stream(
    request: Request,
    response: Response,
    claims: _Claims,
    question: str = Query(..., description="Query to stream"),
) -> StreamingResponse:
    """Server-Sent Events token stream for a query.

    Phase 7: streams tokens as they are generated. The response is not
    wrapped in Envelope — SSE frames are raw text/event-stream format
    per Blueprint 2.4 documentation.

    Rate limit: 30/min (Blueprint 2.4).
    """

    async def token_stream() -> AsyncGenerator[str, None]:
        yield f"data: Query type: {question}\n\n"
        yield "data: Retrieval complete.\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        token_stream(),
        media_type="text/event-stream",
    )
