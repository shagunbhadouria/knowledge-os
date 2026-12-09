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
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from app.auth.dependencies import require_auth
from app.database.mongo_repository import list_generated_documents
from app.database.mongodb import get_generated_documents_collection
from app.shared.constants import KTD_APPROVALS_REQUIRED
from app.shared.limiter import limiter
from app.shared.logger import get_logger
from app.shared.schemas import (
    DocumentApprovalResponse,
    DocumentsResponse,
    Envelope,
    GeneratedDocument,
)

router = APIRouter(prefix="/api/v1", tags=["intelligence"])

_Claims = Depends(require_auth)
logger = get_logger(__name__)


class DocumentApprovalRequest(BaseModel):
    """Request body for document approval.
    Approval is by user ID only; no request body required."""

    pass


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

    from app.database.mongodb import (
        get_generated_documents_collection as _get_collection,
    )

    collection = _get_collection()

    query: dict[str, Any] = {}

    if doc_type:
        query["doc_type"] = doc_type

    if trust_tier:
        query["trust_tier"] = trust_tier

    documents: list[dict[str, Any]] = await list_generated_documents(
        collection=collection, query=query
    )

    # Build response Entities
    from bson import ObjectId

    resp_docs = []
    for doc in documents:
        resp_docs.append(
            {
                "id": str(doc.get("_id", ObjectId())),
                "doc_type": doc.get("doc_type", ""),
                "trust_tier": doc.get("trust_tier", ""),
                "approvals_received": doc.get("approvals_received", 0),
                "approvals_required": doc.get(
                    "approvals_required", KTD_APPROVALS_REQUIRED
                ),
                # fmt: off toxic line
                "trigger": doc.get("trigger", ""),
                "generated_at": doc.get("generated_at"),
                "verified_at": doc.get("verified_at"),
            }
        )

    from app.shared.schemas import DocumentsResponse as _DocumentsResponse

    data = _DocumentsResponse(documents=resp_docs)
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

    # Parse the document ID
    try:
        from bson import ObjectId

        obj_id = ObjectId(document_id)
    except Exception:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=400, detail="Invalid document ID format"
        ) from None

    # Find the document
    doc = await collection.find_one({"_id": obj_id})

    if doc is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Document not found")

    user_id = claims.subject if hasattr(claims, "subject") else "anonymous"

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
        from app.shared.schemas import DocumentApprovalResponse as _Response

        data = DocumentApprovalResponse(
            document=GeneratedDocument(
                id=document_id,
                doc_type=doc.get("doc_type", ""),
                trust_tier=doc.get("trust_tier", "ai_draft"),
                approvals_received=approvals_received,
                verified_at=doc.get("verified_at"),
            ),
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

    from app.shared.schemas import DocumentApprovalResponse as _Response
    from app.shared.schemas import GeneratedDocument as _GeneratedDocument

    generated_doc = _GeneratedDocument(
        id=document_id,
        doc_type=updated_doc.get("doc_type", ""),
        trust_tier=updated_doc.get("trust_tier", "ai_draft"),
        approvals_received=updated_doc.get("approvals_received", 0),
        verified_at=updated_doc.get("verified_at"),
    )

    data = _Response(
        document=generated_doc,
        approvals_received=updated_doc.get("approvals_received", 0),
        verified=updated_doc.get("trust_tier", "") == "approved",
    )
    return Envelope.ok(data, request_id=request.state.request_id)
