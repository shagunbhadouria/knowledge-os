"""Entity review-queue and merge routes (A4).

GET  /entities/review                     pending candidate pairs
POST /entities/review/{item_id}/merge     reversible merge via merge_undo
POST /entities/review/{item_id}/reject    reject a candidate pair
GET  /entities/merges                     recent merges (for undo)
POST /entities/merges/{merge_id}/undo     undo a recorded merge
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.entity_resolution import merge_undo, review_queue
from app.entity_resolution.merge_undo import MergeEvent
from app.entity_resolution.review_queue import ReviewItem
from app.entity_resolution.schemas import (
    MergeEventOut,
    MergeListResponse,
    MergeResponse,
    ReviewActionRequest,
    ReviewActionResponse,
    ReviewItemOut,
    ReviewQueueResponse,
)
from app.shared.constants import (
    ENTITY_REVIEW_QUEUE_STATUS_PENDING,
    RATE_LIMIT_ENTITY_REVIEW,
    RATE_LIMIT_ENTITY_REVIEW_ACTION,
)
from app.shared.errors import ValidationError
from app.shared.limiter import limiter
from app.shared.schemas import Envelope

router = APIRouter(prefix="/api/v1", tags=["entities"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


def _item_out(item: ReviewItem) -> ReviewItemOut:
    return ReviewItemOut(
        pair_key=item.pair_key,
        incoming_name=item.incoming_name,
        candidate_canonical_name=item.candidate_canonical_name,
        confidence=item.confidence,
        lexical=item.lexical,
        semantic=item.semantic,
        graph=item.graph,
        deciding_stage=item.deciding_stage,
        status=item.status,
        created_at=item.created_at,
        resolved_at=item.resolved_at,
        resolution_note=item.resolution_note,
        merge_id=item.merge_id,
    )


def _merge_out(event: MergeEvent) -> MergeEventOut:
    return MergeEventOut(
        merge_id=event.merge_id,
        kept_canonical_name=event.kept_canonical_name,
        merged_canonical_name=event.merged_canonical_name,
        merge_confidence=event.merge_confidence,
        resolution_stage=event.resolution_stage,
        merged_at=event.merged_at,
        undone_at=event.undone_at,
    )


@router.get("/entities/review", response_model=Envelope[ReviewQueueResponse])
@limiter.limit(RATE_LIMIT_ENTITY_REVIEW)
async def list_review_items(
    request: Request,
    response: Response,
    claims: _Claims,
    limit: int = Query(50, ge=1, le=200),
) -> Envelope[ReviewQueueResponse]:
    """List pending candidate pairs, highest confidence first."""

    items = await review_queue.list_pending(limit=limit)
    return Envelope.ok(
        ReviewQueueResponse(items=[_item_out(item) for item in items]),
        request_id=request.state.request_id,
    )


@router.post("/entities/review/{item_id}/merge", response_model=Envelope[MergeResponse])
@limiter.limit(RATE_LIMIT_ENTITY_REVIEW_ACTION)
async def merge_review_item(
    request: Request,
    response: Response,
    claims: _Claims,
    item_id: str,
    body: ReviewActionRequest | None = None,
) -> Envelope[MergeResponse]:
    """Merge the pair through merge_undo, then mark the item merged."""

    item = await review_queue.get_item(item_id)
    if item.status != ENTITY_REVIEW_QUEUE_STATUS_PENDING:
        raise ValidationError(f"Review item {item_id!r} is already {item.status}.")
    event = await merge_undo.record_merge(
        item.candidate_canonical_name,
        item.incoming_name,
        merge_confidence=item.confidence,
        resolution_stage=item.deciding_stage,
    )
    resolved = await review_queue.resolve_item(
        item_id,
        approve=True,
        note=body.note if body else None,
        merge_id=event.merge_id,
    )
    return Envelope.ok(
        MergeResponse(
            item=_item_out(resolved),
            merge_id=event.merge_id,
            kept_canonical_name=event.kept_canonical_name,
            merged_canonical_name=event.merged_canonical_name,
        ),
        request_id=request.state.request_id,
    )


@router.post(
    "/entities/review/{item_id}/reject", response_model=Envelope[ReviewActionResponse]
)
@limiter.limit(RATE_LIMIT_ENTITY_REVIEW_ACTION)
async def reject_review_item(
    request: Request,
    response: Response,
    claims: _Claims,
    item_id: str,
    body: ReviewActionRequest | None = None,
) -> Envelope[ReviewActionResponse]:
    """Reject the pair; no graph change is made."""

    item = await review_queue.get_item(item_id)
    if item.status != ENTITY_REVIEW_QUEUE_STATUS_PENDING:
        raise ValidationError(f"Review item {item_id!r} is already {item.status}.")
    resolved = await review_queue.resolve_item(
        item_id, approve=False, note=body.note if body else None
    )
    return Envelope.ok(
        ReviewActionResponse(item=_item_out(resolved)),
        request_id=request.state.request_id,
    )


@router.get("/entities/merges", response_model=Envelope[MergeListResponse])
@limiter.limit(RATE_LIMIT_ENTITY_REVIEW)
async def list_merges(
    request: Request,
    response: Response,
    claims: _Claims,
    limit: int = Query(50, ge=1, le=200),
) -> Envelope[MergeListResponse]:
    """Recent merges, newest first, for the undo action."""

    events = await merge_undo.list_merges(limit=limit)
    return Envelope.ok(
        MergeListResponse(merges=[_merge_out(event) for event in events]),
        request_id=request.state.request_id,
    )


@router.post("/entities/merges/{merge_id}/undo", response_model=Envelope[MergeEventOut])
@limiter.limit(RATE_LIMIT_ENTITY_REVIEW_ACTION)
async def undo_entity_merge(
    request: Request,
    response: Response,
    claims: _Claims,
    merge_id: str,
) -> Envelope[MergeEventOut]:
    """Undo a merge and return its review item to the pending queue."""

    event = await merge_undo.undo_merge(merge_id)
    await review_queue.reopen_for_merge(merge_id)
    return Envelope.ok(_merge_out(event), request_id=request.state.request_id)
