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

    # Use verification_requests field consistently with document creation
    approvals_list = doc.get("verification_requests", [])

    # Check ALREADY_APPROVED
    user_approved = False
    for approval in approvals_list or []:
        if approval.get("user_id") == user_id:
            user_approved = True
            break

    if user_approved:
        from app.shared.errors import AlreadyApprovedError

        raise AlreadyApprovedError("User has already approved this document")

    # Top-3 check: only the top-3 contributors for the subject entity may
    # approve. The JWT user_id/email is mapped to an Entity canonical name;
    # when there is no mapping, or the user is not among the top-3, the
    # approval is rejected.
    subject_entity_id = doc.get("subject_entity_id", "")
    if subject_entity_id:
        from app.database.neo4j import get_driver as _get_neo4j_driver

        driver = _get_neo4j_driver()
        if driver is not None:
            user_entity_candidates = {claims.user_id, claims.email}
            async with driver.session() as session:
                result = await session.run(
                    "MATCH (e:Entity {canonical_name: $name})-"
                    "[r:EXPERTISE_IN]->(c:Concept) "
                    "RETURN e.canonical_name AS entity, "
                    "r.contribution_score AS score "
                    "ORDER BY r.contribution_score DESC LIMIT 3",
                    name=subject_entity_id,
                )
                top3_rows = await result.data()
            if top3_rows:
                top_entities = {str(row.get("entity", "")) for row in top3_rows}
                if not (user_entity_candidates & top_entities):
                    from app.shared.errors import UnauthorizedError

                    raise UnauthorizedError(
                        "Only the top-3 contributors may approve this document."
                    )

    # Atomic update with $addToSet to prevent race conditions
    new_approval = {"user_id": user_id, "approved_at": datetime.now(UTC).isoformat()}

    # Use find_one_and_update for atomic operation
    updated_doc = await collection.find_one_and_update(
        {"_id": obj_id, "verification_requests.user_id": {"$ne": user_id}},
        {
            "$push": {"verification_requests": new_approval},
            "$inc": {"approvals_received": 1},
        },
        return_document=True,
    )

    # If find_one_and_update returned None, the user already approved (race condition)
    if updated_doc is None:
        from app.shared.errors import AlreadyApprovedError

        raise AlreadyApprovedError("User has already approved this document")

    # Check if we now have enough approvals to promote
    new_approvals_received = int(updated_doc.get("approvals_received", 0))
    if new_approvals_received >= KTD_APPROVALS_REQUIRED:
        # Promote to community_verified
        await collection.update_one(
            {"_id": obj_id},
            {
                "$set": {
                    "trust_tier": "community_verified",
                    "verified_at": datetime.now(UTC).isoformat(),
                }
            },
        )
        refreshed_doc = await collection.find_one({"_id": obj_id})
        if refreshed_doc is None:
            raise OmniRAGError("Document disappeared during approval")
        updated_doc = refreshed_doc

    if updated_doc is None:
        raise OmniRAGError("Document disappeared during approval")

    data = DocumentApprovalResponse(
        document=_document_out(updated_doc),
        approvals_received=int(updated_doc.get("approvals_received", 0)),
        verified=updated_doc.get("trust_tier", "") == "community_verified",
    )
    return Envelope.ok(data, request_id=request.state.request_id)
