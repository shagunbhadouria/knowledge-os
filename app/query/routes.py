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

    # Both retrieval paths return the same payload (app/query/answer.py), so
    # the JSON endpoint no longer builds its own answer or citations.
    citations = [
        Citation(
            source_id=str(citation.get("source_id", "")),
            url=citation.get("url"),
            excerpt=citation.get("excerpt"),
        )
        for citation in result.get("citations", [])
    ]
    guard = result.get("guard") or {}
    response_model = QueryResponse(
        answer=str(result.get("answer", "")),
        citations=citations,
        confidence=float(result.get("confidence", 0.0)),
        query_type=str(result.get("query_type", "FACTUAL")),
        agents_used=list(result.get("agents_used", [])),
        support_ratio=float(guard.get("support_ratio", 1.0)),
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
