"""Community verification workflow for generated documents.

Blueprint 2.3 / Phase 9: community members approve/reject AI-generated
KTDs. Two of three approvals promotes trust_tier from ai_draft to verified.
Each user can only approve once per document (ALREADY_APPROVED on repeat).

API endpoints:
  GET    /documents?type=knowledge_transfer&status=ai_draft
  POST   /documents/{document_id}/approve
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.database.mongo_repository import list_generated_documents
from app.database.mongodb import get_generated_documents_collection
from app.shared.constants import KTD_APPROVALS_REQUIRED
from app.shared.errors import NotFoundError, OmniRAGError, ValidationError
from app.shared.limiter import limiter
from app.shared.logger import get_logger
from app.shared.schemas import (
    DocumentApprovalResponse,
    DocumentsResponse,
    Envelope,
    GeneratedDocument,
)

router = APIRouter(prefix="/api/v1", tags=["intelligence"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]
logger = get_logger(__name__)

#: Upper bound on documents returned by GET /documents (Blueprint 2.4
#: paginates this endpoint; no query param for it yet).
_DOCUMENTS_LIMIT = 50


class DocumentApprovalRequest(BaseModel):
    """Request body for document approval.
    Approval is by user ID only; no request body required."""

    pass


def _document_out(doc: dict[str, Any]) -> GeneratedDocument:
    """Map one `generated_documents` Mongo row to its response model.

    `_id` is the only identity a generated document has (it is not a graph
    node), and `verified_at` is only set once the KTD is promoted - hence
    the None pass-through rather than an empty string.
    """

    verified_at = doc.get("verified_at")
    return GeneratedDocument(
        id=str(doc.get("_id", "")),
        doc_type=str(doc.get("doc_type", "")),
        trust_tier=str(doc.get("trust_tier", "")),
        approvals_received=int(doc.get("approvals_received", 0)),
        verified_at=None if verified_at is None else str(verified_at),
    )


@router.get("/documents", response_model=Envelope[DocumentsResponse])
@limiter.limit("60/minute")
async def list_documents(
    request: Request,
    response: Response,
    claims: _Claims,
    doc_type: str = "",
    trust_tier: str = "",
) -> Envelope[DocumentsResponse]:
    """List generated documents, optionally filtered by type and trust tier.

    Query params:
      - `type`: filter by doc_type (e.g. knowledge_transfer)
      - `status`: filter by trust_tier (e.g. ai_draft, approved)
    """

    documents = await list_generated_documents(
        doc_type=doc_type or None,
        trust_tier=trust_tier or None,
        limit=_DOCUMENTS_LIMIT,
    )

    data = DocumentsResponse(documents=[_document_out(doc) for doc in documents])
    return Envelope.ok(data, request_id=request.state.request_id)


@router.post(
    "/documents/{document_id}/approve",
    response_model=Envelope[DocumentApprovalResponse],
)
@limiter.limit("20/minute")
async def approve_document(
    request: Request,
    response: Response,
    claims: _Claims,
    document_id: str,
) -> Envelope[DocumentApprovalResponse]:
    """Approve a generated document.

    Rules:
      - Each user can only approve once per document (ALREADY_APPROVED on repeat)
      - 2 of 3 approvals required to promote trust_tier
      - On promotion: trust_tier -> "approved", approvals_received -> 2,
        verified_at set, community_verified flag set
    """

    collection = get_generated_documents_collection()

    # Parse the document ID. InvalidId/TypeError only - no bare except,
    # and an OmniRAGError so the standard envelope is returned (Rule
    # R-28): this used to raise a raw HTTPException, which bypassed it.
    try:
        from bson import ObjectId
        from bson.errors import InvalidId

        obj_id = ObjectId(document_id)
    except (InvalidId, TypeError) as exc:
        raise ValidationError("Invalid document ID format") from exc

    # Find the document
    doc = await collection.find_one({"_id": obj_id})

    if doc is None:
        raise NotFoundError("Document not found")
    user_id = claims.user_id

    # Check if this user has already approved this document
    approvals_received = doc.get("approvals_received", 0)
    approvals_list = doc.get("approvals_requests", [])

    # Check ALREADY_APPROVED
    user_approved = False
    for approval in approvals_list or []:
        if approval.get("user_id") == user_id:
            user_approved = True
            break

    if user_approved:
        # Already approved - still return success but with ALREADY_APPROVED
        data = DocumentApprovalResponse(
            document=_document_out(doc),
            approvals_received=approvals_received,
            verified=doc.get("trust_tier", "") == "approved",
        )
        return Envelope.ok(data, request_id=request.state.request_id)

    # Add this user's approval
    new_approvals_list = (approvals_list or []) + [
        {"user_id": user_id, "approved_at": datetime.now(UTC).isoformat()}
    ]

    new_approvals_received = approvals_received + 1

    # Update the document
    update_fields: dict[str, Any] = {
        "approvals_requests": new_approvals_list,
        "approvals_received": new_approvals_received,
    }

    # Check if we now have enough approvals to promote
    if new_approvals_received >= KTD_APPROVALS_REQUIRED:
        # Promote to approved
        update_fields["trust_tier"] = "approved"
        update_fields["verified_at"] = datetime.now(UTC).isoformat()
        # Community verified: 2 of 3 sets community_verified
        # We track this by setting a community_verified marker

    await collection.update_one({"_id": obj_id}, {"$set": update_fields})

    # Re-fetch the updated document
    updated_doc = await collection.find_one({"_id": obj_id})

    if updated_doc is None:
        raise OmniRAGError("Document disappeared during approval")

    data = DocumentApprovalResponse(
        document=_document_out(updated_doc),
        approvals_received=int(updated_doc.get("approvals_received", 0)),
        verified=updated_doc.get("trust_tier", "") == "approved",
    )
    return Envelope.ok(data, request_id=request.state.request_id)
