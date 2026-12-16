"""Ingestion service (Rule R-48 layer 2): UnifiedEvent -> MongoDB
raw_events -> Redis Stream.

Blueprint 2.7 steps 4-5: store the event as 'pending', publish its
_id to the stream, return - the API never waits on classification or
graph work. Order matters: Mongo first (so a published id always
resolves to a document), stream second. If the publish fails the
document is marked failed so a redelivery requeues it (see
deduplication.py) instead of being swallowed as a duplicate.

Phase 10: the stream is now trimmed with XTRIM MINID by age after
processing each batch (see stream_consumer.py). Trimming removes
entries older than INGESTION_STREAM_TRIM_MAX_AGE_SECONDS.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from app.database import redis as redis_module
from app.database.mongo_repository import (
    insert_raw_event,
    update_raw_event_processing_status,
)
from app.ingestion.deduplication import DedupDecision, check_duplicate
from app.shared.constants import (
    INGESTION_ERROR_MESSAGE_MAX_CHARS,
    INGESTION_FANOUT_CONCURRENCY,
    INGESTION_STREAM_NAME,
)
from app.shared.errors import ServiceUnavailableError
from app.shared.event_schema import PrivacyLevel, ProcessingState, UnifiedEvent
from app.shared.logger import get_logger

logger = get_logger(__name__)

# Until the consumer classifies an event, raw_events.privacy_level holds
# the Blueprint 8.1 default. processing_status stays "pending" until
# then, which is what marks the level as provisional.
PROVISIONAL_PRIVACY_LEVEL = PrivacyLevel.INTERNAL_KNOWLEDGE


@dataclass(frozen=True)
class IngestResult:
    """event_id is the first event's raw_events _id (or the existing
    one for a pure duplicate); queued is True only if at least one event
    was newly published."""

    event_id: str
    queued: bool
    queued_count: int
    duplicate_count: int


def raw_payload_for(event: UnifiedEvent, payload: dict[str, Any]) -> dict[str, Any]:
    """The original payload to store with one event. A GitHub push fans
    out to one event per commit, so storing the whole push N times would
    multiply storage by N: keep the push context plus just that commit."""

    sha = event.metadata.get("sha")
    if "commits" in payload and sha:
        context = {k: v for k, v in payload.items() if k not in ("commits",)}
        matching = [c for c in payload["commits"] if c.get("id") == sha]
        return {**context, "commits": matching}
    return payload


async def _publish(raw_event_id: str, event: UnifiedEvent) -> None:
    """XADD the event reference. On failure mark the raw event failed
    (best effort) and raise 503 so the sender can retry."""

    fields: dict[Any, Any] = {  # redis-py's xadd key/value union is invariant
        "raw_event_id": raw_event_id,
        "external_id": event.external_id,
        "source_type": event.source_type.value,
    }
    # R-NEW: the request's correlation_id crosses the queue so consumer
    # logs can be joined back to the webhook that produced them.
    correlation_id = structlog.contextvars.get_contextvars().get("correlation_id")
    if correlation_id:
        fields["correlation_id"] = str(correlation_id)
    try:
        await redis_module.get_client().xadd(INGESTION_STREAM_NAME, fields)
    except (RedisError, OSError) as exc:
        logger.error("ingest.publish_failed", external_id=event.external_id)
        await update_raw_event_processing_status(
            event.external_id,
            status=ProcessingState.FAILED,
            error_message=f"queue_unavailable: {exc}"[
                :INGESTION_ERROR_MESSAGE_MAX_CHARS
            ],
        )
        raise ServiceUnavailableError(
            "Ingestion queue is unavailable. Please retry."
        ) from exc


async def _insert_new(
    event: UnifiedEvent, payload: dict[str, Any], received_at: datetime
) -> str:
    return await insert_raw_event(
        source_type=event.source_type.value,
        external_id=event.external_id,
        raw_payload=raw_payload_for(event, payload),
        normalized_event=event.model_dump(mode="json"),
        privacy_level=PROVISIONAL_PRIVACY_LEVEL.value,
        ingested_at=received_at,
    )


async def _ingest_one(
    event: UnifiedEvent, payload: dict[str, Any], received_at: datetime
) -> tuple[str, bool]:
    """Returns (raw_event_id, newly_queued).

    Insert FIRST and let the unique external_id index decide: the common
    case (a new event) costs one database round trip, not a lookup plus
    an insert. That matters because the webhook must answer in <50ms and
    MongoDB Atlas is a network hop away. Only on a duplicate-key
    conflict do we look the existing document up, to tell a true
    duplicate from a failed event that should be requeued.
    """

    try:
        raw_event_id = await _insert_new(event, payload, received_at)
    except DuplicateKeyError:
        existing = await check_duplicate(event.external_id)
        if existing.decision is DedupDecision.REQUEUE and existing.raw_event_id:
            await update_raw_event_processing_status(
                event.external_id, status=ProcessingState.PENDING
            )
            await _publish(existing.raw_event_id, event)
            return existing.raw_event_id, True
        return existing.raw_event_id or "", False
    await _publish(raw_event_id, event)
    return raw_event_id, True


async def ingest_events(
    events: list[UnifiedEvent], payload: dict[str, Any], *, received_at: datetime
) -> IngestResult | None:
    """Store + publish each event. Returns None when `events` is empty
    (nothing ingestible in this delivery).

    A push can carry thousands of commits, and the webhook must answer
    inside the sender's timeout, so events run concurrently (bounded by
    INGESTION_FANOUT_CONCURRENCY). Every event is allowed to finish its
    own insert -> publish (or mark itself failed) before any error is
    raised: cancelling mid-event could leave a stored-but-unpublished
    document that a redelivery would then misread as a duplicate.
    """

    if not events:
        return None
    gate = asyncio.Semaphore(INGESTION_FANOUT_CONCURRENCY)

    async def bounded(event: UnifiedEvent) -> tuple[str, bool]:
        async with gate:
            return await _ingest_one(event, payload, received_at)

    outcomes = await asyncio.gather(
        *(bounded(e) for e in events), return_exceptions=True
    )
    results: list[tuple[str, bool]] = []
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome
        results.append(outcome)
    queued = sum(1 for _id, newly_queued in results if newly_queued)
    return IngestResult(
        event_id=results[0][0],
        queued=queued > 0,
        queued_count=queued,
        duplicate_count=len(events) - queued,
    )
