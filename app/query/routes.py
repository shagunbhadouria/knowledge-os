"""Query entry point routes — classifies query type, routes to
retrieval or agent pipeline (Blueprint 3.1).

Phase 2: stubs only. Real hybrid retrieval lands in Phase 7, the
LangGraph agent pipeline in Phase 8.

Phase 4: JWT auth (require_auth) and slowapi rate limiting applied -
both routes are Auth: JWT per the Blueprint 2.4 API table, and must
reject an unauthenticated caller with 401 before reaching the "not
implemented yet" logic, same as every other protected stub this
phase.

CR-03 envelope retrofit (this session): POST /query now wraps its
future success payload in Envelope[X] (user confirmed Option B). GET
/query/stream deliberately does NOT get an Envelope response_model -
Blueprint 2.4 documents it as an SSE token stream, not a single JSON
body; wrapping it in Envelope would be actively wrong once Phase 7
implements real streaming, not just premature.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.shared.constants import RATE_LIMIT_QUERY
from app.shared.errors import EndpointNotImplementedError
from app.shared.limiter import limiter
from app.shared.schemas import Envelope, QueryRequest, QueryResponse

router = APIRouter(prefix="/api/v1", tags=["query"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


@router.post("/query", response_model=Envelope[QueryResponse])
@limiter.limit(RATE_LIMIT_QUERY)
async def query(
    request: Request, response: Response, claims: _Claims, body: QueryRequest
) -> Envelope[QueryResponse]:
    """Ask a question, get a full answer with citations and
    confidence. Rate limit: 30/min. Implemented in Phase 7."""

    raise EndpointNotImplementedError("POST /query is not implemented yet.")


@router.get("/query/stream")
@limiter.limit(RATE_LIMIT_QUERY)
async def query_stream(request: Request, response: Response, claims: _Claims) -> None:
    """Server-Sent Events token stream for a query. Rate limit:
    30/min. Implemented in Phase 7."""

    raise EndpointNotImplementedError("GET /query/stream is not implemented yet.")
