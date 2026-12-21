"""Community verification workflow for generated documents.
Blueprint 2.3 / Phase 9: community members approve/reject AI-generated
KTDs. Two of three approvals promotes trust_tier from ai_draft to verified.
Each user can only approve once per document (ALREADY_APPROVED on repeat).
API endpoints:
  GET    /documents?type=knowledge_transfer&status=ai_draft
  GET    /documents/{document_id}
  POST   /documents/{document_id}/approve
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.auth.repository import find_user_name_by_google_sub
from app.database.mongo_repository import list_generated_documents
from app.database.mongodb import get_generated_documents_collection
from app.shared.constants import KTD_APPROVALS_REQUIRED
from app.shared.errors import (
    NotFoundError,
    OmniRAGError,
    UnauthorizedError,
    ValidationError,
)
from app.shared.limiter import limiter
from app.shared.logger import get_logger
from app.shared.schemas import (
    DocumentApproval,
    DocumentApprovalResponse,
    DocumentDetailResponse,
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


def _document_out(doc: dict[str, Any]) -> GeneratedDocument:
    """Map one `generated_documents` Mongo row to its response model.
    `_id` is the only identity a generated document has (it is not a graph
    node), and `verified_at` is only set once the KTD is promoted - hence
    the None pass-through rather than an empty string.
    """
    verified_at = doc.get("verified_at")
    subject_entity_id = doc.get("subject_entity_id")
    return GeneratedDocument(
        id=str(doc.get("_id", "")),
        doc_type=str(doc.get("doc_type", "")),
        trust_tier=str(doc.get("trust_tier", "")),
        subject_entity_id=(
            None if subject_entity_id is None else str(subject_entity_id)
        ),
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
    type: str = "",  # alias for doc_type
    status: str = "",  # alias for trust_tier
) -> Envelope[DocumentsResponse]:
    """List generated documents, optionally filtered by type and trust tier.
    Query params:
      - `type`: filter by doc_type; alias for `doc_type`
      - `status`: filter by trust_tier; alias for `trust_tier`
    Old param names (`doc_type`, `trust_tier`) are kept as aliases;
    callers using either set will continue to work.
    """
    # Accept both new and old param names; old names take precedence
    if type:
        doc_type = type
    if status:
        trust_tier = status
    documents = await list_generated_documents(
        doc_type=doc_type or None,
        trust_tier=trust_tier or None,
        limit=_DOCUMENTS_LIMIT,
    )
    data = DocumentsResponse(documents=[_document_out(doc) for doc in documents])
    return Envelope.ok(data, request_id=request.state.request_id)


async def _approval_out(approval: dict[str, Any]) -> DocumentApproval:
    """One approval row with the stored person name when one exists."""
    user_id = str(approval.get("user_id", ""))
    name = approval.get("approver_name") or await find_user_name_by_google_sub(user_id)
    return DocumentApproval(
        user_id=user_id,
        approver_name=name or user_id,
        approved_at=str(approval.get("approved_at", "")),
    )


@router.get("/documents/{document_id}", response_model=Envelope[DocumentDetailResponse])
@limiter.limit("60/minute")
async def get_document(
    request: Request, response: Response, claims: _Claims, document_id: str
) -> Envelope[DocumentDetailResponse]:
    """Full document text and approvals, so reviewers can read before approving."""
    collection = get_generated_documents_collection()
    doc = await collection.find_one({"_id": _parse_document_id(document_id)})
    if doc is None:
        raise NotFoundError("Document not found")
    approvals = [
        await _approval_out(item) for item in doc.get("verification_requests") or []
    ]
    data = DocumentDetailResponse(
        document=_document_out(doc),
        content=str(doc.get("content", "")),
        approvals_required=int(doc.get("approvals_required", KTD_APPROVALS_REQUIRED)),
        approvals=approvals,
    )
    return Envelope.ok(data, request_id=request.state.request_id)


def _parse_document_id(document_id: str) -> Any:
    """Parse an ObjectId or raise the standard ValidationError."""
    from bson import ObjectId
    from bson.errors import InvalidId

    try:
        return ObjectId(document_id)
    except (InvalidId, TypeError) as exc:
        raise ValidationError("Invalid document ID format") from exc


async def _reject_duplicate(doc: dict[str, Any], claims: Any) -> None:
    from app.shared.errors import AlreadyApprovedError

    candidates = await _claim_candidates(claims)
    current_user_id = str(getattr(claims, "user_id", ""))
    for approval in doc.get("verification_requests") or []:
        existing_user_id = str(approval.get("user_id", ""))
        if existing_user_id == current_user_id:
            raise AlreadyApprovedError("User has already approved this document")
        # Match by display name too, so the same person with a different
        # account cannot approve twice.
        existing_name = approval.get("approver_name")
        if existing_name and existing_name in candidates:
            raise AlreadyApprovedError("User has already approved this document")


async def _claim_candidates(claims: Any) -> set[str]:
    """Identities that may match a contributor, including the stored user name."""
    candidates = {
        str(value)
        for value in (
            getattr(claims, "user_id", ""),
            getattr(claims, "email", ""),
            getattr(claims, "name", ""),
        )
        if value
    }
    if not getattr(claims, "name", ""):
        user_name = await find_user_name_by_google_sub(
            str(getattr(claims, "user_id", ""))
        )
        if user_name:
            candidates.add(user_name)
    return candidates


async def _enforce_top3(doc: dict[str, Any], claims: Any) -> None:
    """Reject an approver who is not in the document's top-3 contributors."""
    subject_entity_id = doc.get("subject_entity_id", "")
    if not subject_entity_id:
        raise UnauthorizedError(
            "Top-3 contributors cannot be determined for this document."
        )
    from app.database.neo4j import get_driver as _get_neo4j_driver

    driver = _get_neo4j_driver()
    if driver is None:
        raise UnauthorizedError(
            "Top-3 contributors cannot be determined for this document."
        )
    candidates = await _claim_candidates(claims)
    async with driver.session() as session:
        result = await session.run(
            "MATCH (subject:Entity {canonical_name: $name})-"
            "[:EXPERTISE_IN]->(c:Concept) "
            "MATCH (e:Entity)-[r:EXPERTISE_IN]->(c) "
            "RETURN e.canonical_name AS entity, "
            "sum(r.contribution_score) AS score "
            "ORDER BY score DESC LIMIT 3",
            name=subject_entity_id,
        )
        top3_rows = await result.data()
    if not top3_rows:
        raise UnauthorizedError(
            "Top-3 contributors cannot be determined for this document."
        )
    top_entities = {str(row.get("entity", "")) for row in top3_rows}
    if not (candidates & top_entities):
        raise UnauthorizedError(
            "Only the top-3 contributors may approve this document."
        )


async def _apply_approval(
    collection: Any, obj_id: Any, user_id: str, approver_name: str | None = None
) -> dict[str, Any]:
    """Atomically add one approval; raise if it was already present."""

    from app.shared.errors import AlreadyApprovedError

    new_approval = {"user_id": user_id, "approved_at": datetime.now(UTC).isoformat()}
    if approver_name:
        new_approval["approver_name"] = approver_name
    updated_doc = await collection.find_one_and_update(
        {"_id": obj_id, "verification_requests.user_id": {"$ne": user_id}},
        {
            "$push": {"verification_requests": new_approval},
            "$inc": {"approvals_received": 1},
        },
        return_document=True,
    )
    if updated_doc is None:
        raise AlreadyApprovedError("User has already approved this document")
    return dict(updated_doc)


async def _promote_if_ready(
    collection: Any, obj_id: Any, updated_doc: dict[str, Any]
) -> dict[str, Any]:
    """Promote to community_verified once enough approvals exist."""

    if int(updated_doc.get("approvals_received", 0)) < KTD_APPROVALS_REQUIRED:
        return updated_doc
    await collection.update_one(
        {"_id": obj_id},
        {
            "$set": {
                "trust_tier": "community_verified",
                "verified_at": datetime.now(UTC).isoformat(),
            }
        },
    )
    refreshed = await collection.find_one({"_id": obj_id})
    if refreshed is None:
        raise OmniRAGError("Document disappeared during approval")
    return dict(refreshed)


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
    """Approve a document once per user; top-3 contributors only."""

    collection = get_generated_documents_collection()
    obj_id = _parse_document_id(document_id)
    doc = await collection.find_one({"_id": obj_id})
    if doc is None:
        raise NotFoundError("Document not found")
    # DENIAL: document already verified
    if str(doc.get("trust_tier", "")) == "community_verified":
        raise UnauthorizedError("Document is already verified.")
    user_id = claims.user_id
    await _reject_duplicate(doc, claims)
    await _enforce_top3(doc, claims)
    approver_name = getattr(claims, "name", None)
    updated_doc = await _apply_approval(collection, obj_id, user_id, approver_name)
    updated_doc = await _promote_if_ready(collection, obj_id, updated_doc)

    data = DocumentApprovalResponse(
        document=_document_out(updated_doc),
        approvals_received=int(updated_doc.get("approvals_received", 0)),
        verified=updated_doc.get("trust_tier", "") == "community_verified",
    )
    return Envelope.ok(data, request_id=request.state.request_id)
