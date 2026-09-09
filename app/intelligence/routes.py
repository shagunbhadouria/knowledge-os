"""Intelligence feature routes — expert routing, knowledge gaps,
generated documents, and community verification.

Phase 2: stubs only. Real implementations land in Phase 9.

Phase 4: JWT auth (require_auth) and slowapi rate limiting applied to
all four routes - Auth: JWT per the Blueprint 2.4 API table.

CR-03 envelope retrofit (this session): every success response now
wraps its payload in Envelope[X] (user confirmed Option B).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.shared.constants import (
    RATE_LIMIT_DOCUMENTS,
    RATE_LIMIT_DOCUMENTS_APPROVE,
    RATE_LIMIT_EXPERTS,
    RATE_LIMIT_GAPS,
)
from app.shared.errors import EndpointNotImplementedError
from app.shared.limiter import limiter
from app.shared.schemas import (
    DocumentApprovalResponse,
    DocumentsResponse,
    Envelope,
    ExpertsResponse,
    GapsResponse,
)

router = APIRouter(prefix="/api/v1", tags=["intelligence"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


@router.get("/experts/{concept}", response_model=Envelope[ExpertsResponse])
@limiter.limit(RATE_LIMIT_EXPERTS)
async def experts_for_concept(
    request: Request, response: Response, claims: _Claims, concept: str
) -> Envelope[ExpertsResponse]:
    """Contribution-weighted expert list for a concept, plus gap risk.
    Rate limit: 60/min. Implemented in Phase 9."""

    raise EndpointNotImplementedError(f"GET /experts/{concept} is not implemented yet.")


@router.get("/gaps", response_model=Envelope[GapsResponse])
@limiter.limit(RATE_LIMIT_GAPS)
async def knowledge_gaps(
    request: Request, response: Response, claims: _Claims
) -> Envelope[GapsResponse]:
    """Unanswered questions and undocumented high-traffic concepts.
    Rate limit: 60/min. Implemented in Phase 9."""

    raise EndpointNotImplementedError("GET /gaps is not implemented yet.")


@router.get("/documents", response_model=Envelope[DocumentsResponse])
@limiter.limit(RATE_LIMIT_DOCUMENTS)
async def list_documents(
    request: Request, response: Response, claims: _Claims
) -> Envelope[DocumentsResponse]:
    """AI-generated documents (KTDs, gap reports, drift summaries).
    Rate limit: 60/min. Implemented in Phase 9."""

    raise EndpointNotImplementedError("GET /documents is not implemented yet.")


@router.post(
    "/documents/{document_id}/approve",
    response_model=Envelope[DocumentApprovalResponse],
)
@limiter.limit(RATE_LIMIT_DOCUMENTS_APPROVE)
async def approve_document(
    request: Request, response: Response, claims: _Claims, document_id: str
) -> Envelope[DocumentApprovalResponse]:
    """Community verification approval — promotes trust_tier at 2 of 3
    approvals. Rate limit: 20/min. Implemented in Phase 9."""

    raise EndpointNotImplementedError(
        f"POST /documents/{document_id}/approve is not implemented yet."
    )
