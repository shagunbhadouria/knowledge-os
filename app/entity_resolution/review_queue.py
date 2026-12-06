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
            created_at=document["created_at"],
            resolved_at=document.get("resolved_at"),
            resolution_note=document.get("resolution_note"),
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


async def enqueue(result: ResolutionResult) -> ReviewItem | None:
    """Queue a REVIEW-band result. Returns None for any other decision.

    Only the best candidate is queued: the resolver already picks the most
    likely identity, and queueing every candidate above 0.60 would turn one
    ambiguous handle into five review items.
    """

    if result.decision is not ResolutionDecision.REVIEW:
        return None
    if not result.candidates:
        return None

    best = max(result.candidates, key=lambda c: (c.confidence, c.canonical_name))
    key = pair_key(result.name, best.canonical_name)
    now = datetime.now(UTC)

    update = {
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

    async def _upsert() -> dict[str, Any] | None:
        return await get_entity_review_queue_collection().find_one_and_update(
            {"pair_key": key},
            update,
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

    try:
        document = await _upsert()
    except DuplicateKeyError:
        # Two workers enqueued the same pair at the same instant. The unique
        # pair_key index lets exactly one insert through; the loser takes the
        # update path on the retry, so both callers end up with the same
        # document instead of one of them getting a 500.
        logger.info("entity_resolution.review_enqueue_race", pair_key=key)
        document = await _upsert()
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


async def resolve_item(
    key: str, *, approve: bool, note: str | None = None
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
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if document is None:
        raise NotFoundError(f"Review item {key!r} does not exist.")

    logger.info("entity_resolution.review_resolved", pair_key=key, status=status)
    return ReviewItem.from_document(document)
