"""Deduplication decisions for external source events (Blueprint 3.1).

Webhooks are delivered at-least-once (GitHub redeliveries, Slack
retries), so the same external_id will arrive more than once. This
module answers one question: given an external_id, is it new, a
duplicate to drop, or a previously-failed event to retry?

The unique index on raw_events.external_id (app.database.mongodb)
is the hard guarantee. service.py inserts first and calls this only
after a duplicate-key conflict, to tell a true duplicate from a failed
event that should be requeued - so a new event costs one round trip.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.database.mongo_repository import find_raw_event_by_external_id
from app.shared.event_schema import ProcessingState


class DedupDecision(StrEnum):
    NEW = "new"
    DUPLICATE = "duplicate"
    REQUEUE = "requeue"


@dataclass(frozen=True)
class DedupResult:
    decision: DedupDecision
    raw_event_id: str | None = None


async def check_duplicate(external_id: str) -> DedupResult:
    """NEW -> no raw_events doc exists. DUPLICATE -> one exists in any
    state other than failed (pending/processed/excluded_private): drop
    the delivery. REQUEUE -> one exists with status failed (dead-lettered
    or never reached the queue): reset and publish again."""

    existing = await find_raw_event_by_external_id(external_id)
    if existing is None:
        return DedupResult(DedupDecision.NEW)
    raw_event_id = str(existing["_id"])
    if existing.get("processing_status") == ProcessingState.FAILED:
        return DedupResult(DedupDecision.REQUEUE, raw_event_id)
    return DedupResult(DedupDecision.DUPLICATE, raw_event_id)
