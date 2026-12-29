"""The 0.60-0.85 entity-merge review queue.

The Blueprint defines the band (ENTITY_REVIEW_QUEUE_LOWER_BOUND 0.60 up to
ENTITY_AUTO_MERGE_THRESHOLD 0.85) but never says where those pairs live.
Decision, logged in the CHANGELOG: a MongoDB collection
(MONGODB_ENTITY_REVIEW_QUEUE_COLLECTION), because this is a human work
queue — paginated by status, dismissed, audited — not graph structure. A
Neo4j node would have to be invented for "a merge nobody has answered
yet", and it would then need cleanup semantics the graph does not have.

The queue stores evidence, not just a verdict: every stage's score is kept
so a reviewer can see *why* a pair landed in the band ("same first name,
different surname, no shared sources") instead of re-deriving it.

`pair_key` is the idempotency key: enqueueing the same pair twice updates
the existing pending item (and its confidence, which may have risen with
more evidence) rather than creating a duplicate for a human to answer
twice. This mirrors the Source.external_id dedup rule for ingestion.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.database.mongodb import get_entity_review_queue_collection
from app.entity_resolution.resolver import ResolutionDecision, ResolutionResult
from app.entity_resolution.stage1_lexical import normalize_name
from app.shared.constants import (
    ENTITY_REVIEW_QUEUE_STATUS_MERGED,
    ENTITY_REVIEW_QUEUE_STATUS_PENDING,
    ENTITY_REVIEW_QUEUE_STATUS_REJECTED,
)
from app.shared.errors import NotFoundError
from app.shared.logger import get_logger

logger = get_logger(__name__)


def _utc(value: Any) -> datetime:
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise TypeError(f"unsupported timestamp: {value!r}")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _utc_opt(value: Any) -> datetime | None:
    return None if value is None else _utc(value)


@dataclass(frozen=True)
class ReviewItem:
    """One queued candidate pair."""

    pair_key: str
    incoming_name: str
    candidate_canonical_name: str
    confidence: float
    lexical: float
    semantic: float | None
    graph: float
    deciding_stage: str
    status: str
    created_at: datetime
    resolved_at: datetime | None = None
    resolution_note: str | None = None
    merge_id: str | None = None

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> ReviewItem:
        return cls(
            pair_key=str(document["pair_key"]),
            incoming_name=str(document["incoming_name"]),
            candidate_canonical_name=str(document["candidate_canonical_name"]),
            confidence=float(document["confidence"]),
            lexical=float(document["lexical"]),
            semantic=(
                None
                if document.get("semantic") is None
                else float(document["semantic"])
            ),
            graph=float(document["graph"]),
            deciding_stage=str(document["deciding_stage"]),
            status=str(document["status"]),
            created_at=_utc(document["created_at"]),
            resolved_at=_utc_opt(document.get("resolved_at")),
            resolution_note=document.get("resolution_note"),
            merge_id=document.get("merge_id"),
        )


def pair_key(incoming_name: str, candidate_canonical_name: str) -> str:
    """Order-independent key for a candidate pair.

    Normalised and sorted so "Priya S." / "Priya Sharma" and the reverse
    order hash to the same document — a reviewer must never see the same
    pair twice from two events that named them in opposite order.
    """

    first, second = sorted(
        (normalize_name(incoming_name), normalize_name(candidate_canonical_name))
    )
    return f"{first}|{second}"


def _enqueue_update(
    result: ResolutionResult, best: Any, now: datetime
) -> dict[str, Any]:
    """The $set/$setOnInsert document for one review item."""

    return {
        "$set": {
            "incoming_name": result.name,
            "candidate_canonical_name": best.canonical_name,
            "confidence": best.confidence,
            "lexical": best.lexical,
            "semantic": best.semantic,
            "graph": best.graph,
            "deciding_stage": str(best.deciding_stage),
            "updated_at": now,
        },
        "$setOnInsert": {
            "status": ENTITY_REVIEW_QUEUE_STATUS_PENDING,
            "created_at": now,
            "resolved_at": None,
            "resolution_note": None,
        },
    }


async def _upsert_review(key: str, update: dict[str, Any]) -> dict[str, Any] | None:
    """Upsert one pair, retrying after a concurrent-insert DuplicateKeyError."""

    async def _upsert() -> dict[str, Any] | None:
        return await get_entity_review_queue_collection().find_one_and_update(
            {"pair_key": key},
            update,
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

    try:
        return await _upsert()
    except DuplicateKeyError:
        logger.info("entity_resolution.review_enqueue_race", pair_key=key)
        return await _upsert()


async def enqueue(result: ResolutionResult) -> ReviewItem | None:
    """Queue a REVIEW-band result. Returns None for any other decision."""

    if result.decision is not ResolutionDecision.REVIEW:
        return None
    if not result.candidates:
        return None

    best = max(result.candidates, key=lambda c: (c.confidence, c.canonical_name))
    key = pair_key(result.name, best.canonical_name)
    update = _enqueue_update(result, best, datetime.now(UTC))
    document = await _upsert_review(key, update)
    if document is None:  # pragma: no cover - upsert always returns a doc
        return None
    logger.info(
        "entity_resolution.review_enqueued",
        pair_key=key,
        confidence=round(best.confidence, 4),
    )
    return ReviewItem.from_document(document)


async def list_pending(*, limit: int = 50) -> list[ReviewItem]:
    """Pending items, highest confidence first (near-merges first)."""

    cursor = (
        get_entity_review_queue_collection()
        .find({"status": ENTITY_REVIEW_QUEUE_STATUS_PENDING})
        .sort([("confidence", -1), ("created_at", 1)])
        .limit(limit)
    )
    return [ReviewItem.from_document(document) async for document in cursor]


async def get_item(key: str) -> ReviewItem:
    """Fetch one review item by pair_key, or raise NotFoundError."""

    document = await get_entity_review_queue_collection().find_one({"pair_key": key})
    if document is None:
        raise NotFoundError(f"Review item {key!r} does not exist.")
    return ReviewItem.from_document(document)


async def resolve_item(
    key: str,
    *,
    approve: bool,
    note: str | None = None,
    merge_id: str | None = None,
) -> ReviewItem:
    """Record a human verdict. Does NOT perform the merge.

    Approving is only a decision; the caller then calls
    merge_undo.record_merge so that the resulting merge is reversible like
    every other merge. Keeping the two apart means there is exactly one code
    path that mutates the alias graph.
    """

    status = (
        ENTITY_REVIEW_QUEUE_STATUS_MERGED
        if approve
        else ENTITY_REVIEW_QUEUE_STATUS_REJECTED
    )
    document = await get_entity_review_queue_collection().find_one_and_update(
        {"pair_key": key},
        {
            "$set": {
                "status": status,
                "resolved_at": datetime.now(UTC),
                "resolution_note": note,
                "merge_id": merge_id,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if document is None:
        raise NotFoundError(f"Review item {key!r} does not exist.")

    logger.info("entity_resolution.review_resolved", pair_key=key, status=status)
    return ReviewItem.from_document(document)


async def reopen_for_merge(merge_id: str) -> None:
    """Return the review item for an undone merge to the pending queue."""

    collection = get_entity_review_queue_collection()
    document = await collection.find_one_and_update(
        {"merge_id": merge_id},
        {
            "$set": {
                "status": ENTITY_REVIEW_QUEUE_STATUS_PENDING,
                "resolved_at": None,
                "resolution_note": None,
                "merge_id": None,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if document is None:
        logger.info("entity_resolution.review_reopen_no_item", merge_id=merge_id)
        return
    logger.info(
        "entity_resolution.review_reopened",
        pair_key=str(document["pair_key"]),
        merge_id=merge_id,
    )
