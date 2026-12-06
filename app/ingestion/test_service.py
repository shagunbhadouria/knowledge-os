"""Tests for app/ingestion/service.py + deduplication.py: real
repository code over the in-memory raw_events fake and fakeredis."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.database import redis as redis_module
from app.ingestion import deduplication
from app.ingestion.deduplication import DedupDecision, check_duplicate
from app.ingestion.normaliser import normalise_github_event
from app.ingestion.service import ingest_events, raw_payload_for
from app.ingestion.testing_support import FakeRawEventsCollection
from app.shared.constants import INGESTION_STREAM_NAME
from app.shared.errors import ServiceUnavailableError
from app.shared.event_schema import SourceType, UnifiedEvent

NOW = datetime(2026, 5, 1, tzinfo=UTC)


def _event(
    external_id: str = "slack:message:C1:1.1", text: str = "hello"
) -> UnifiedEvent:
    return UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id=external_id,
        event_type="message",
        content=text,
        author="U1",
        occurred_at=NOW,
    )


async def _stream() -> list[dict[str, str]]:
    entries = await redis_module.get_client().xrange(INGESTION_STREAM_NAME)
    return [fields for _id, fields in entries]


async def test_new_event_is_stored_pending_and_published(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    result = await ingest_events([_event()], {"raw": 1}, received_at=NOW)

    assert result is not None and result.queued and result.queued_count == 1
    (doc,) = _raw_events.docs
    assert doc["processing_status"] == "pending"
    assert doc["privacy_level"] == "internal_knowledge"  # provisional
    assert doc["raw_payload"] == {"raw": 1}
    assert doc["normalized_event"]["content"] == "hello"
    assert doc["neo4j_node_ids"] == [] and doc["processed_at"] is None
    assert str(doc["_id"]) == result.event_id
    assert await _stream() == [
        {
            "raw_event_id": result.event_id,
            "external_id": "slack:message:C1:1.1",
            "source_type": "slack",
        }
    ]


async def test_duplicate_delivery_is_dropped_not_republished(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    first = await ingest_events([_event()], {}, received_at=NOW)
    second = await ingest_events([_event()], {}, received_at=NOW)

    assert first is not None and second is not None
    assert second.queued is False and second.duplicate_count == 1
    assert second.event_id == first.event_id
    assert len(_raw_events.docs) == 1
    assert len(await _stream()) == 1


async def test_processed_and_excluded_events_are_also_duplicates(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    await ingest_events([_event()], {}, received_at=NOW)
    for status in ("processed", "excluded_private"):
        _raw_events.docs[0]["processing_status"] = status
        again = await ingest_events([_event()], {}, received_at=NOW)
        assert again is not None and again.queued is False
    assert len(await _stream()) == 1


async def test_failed_event_is_requeued_on_redelivery_and_error_cleared(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    await ingest_events([_event()], {}, received_at=NOW)
    _raw_events.docs[0].update(processing_status="failed", error_message="boom")

    again = await ingest_events([_event()], {}, received_at=NOW)

    assert again is not None and again.queued is True
    assert _raw_events.docs[0]["processing_status"] == "pending"
    assert _raw_events.docs[0]["error_message"] is None
    assert len(_raw_events.docs) == 1
    assert len(await _stream()) == 2


async def test_new_event_costs_one_database_round_trip_no_lookup_first(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    """The webhook must answer in <50ms and Atlas is a network hop away:
    a new event must insert directly, with no find_one before it."""

    lookups = 0
    real_find = _raw_events.find_one

    async def counting_find(flt: dict[str, Any]) -> Any:
        nonlocal lookups
        lookups += 1
        return await real_find(flt)

    with patch.object(_raw_events, "find_one", new=counting_find):
        result = await ingest_events([_event()], {}, received_at=NOW)

    assert result is not None and result.queued is True
    assert lookups == 0


async def test_duplicate_key_conflict_is_a_duplicate_not_an_error(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    """Concurrent identical deliveries: the unique index rejects the
    loser, which must read as a duplicate pointing at the winner's id."""

    first = await ingest_events([_event()], {}, received_at=NOW)
    results = await asyncio.gather(
        *(ingest_events([_event()], {}, received_at=NOW) for _ in range(5))
    )

    assert first is not None
    for result in results:
        assert result is not None and result.queued is False
        assert result.event_id == first.event_id
    assert len(_raw_events.docs) == 1
    assert len(await _stream()) == 1


async def test_publish_failure_returns_503_marks_failed_and_retry_self_heals(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    client = redis_module.get_client()
    with (
        patch.object(
            client, "xadd", new=AsyncMock(side_effect=RedisConnectionError("down"))
        ),
        pytest.raises(ServiceUnavailableError),
    ):
        await ingest_events([_event()], {}, received_at=NOW)

    (doc,) = _raw_events.docs
    assert doc["processing_status"] == "failed"
    assert "queue_unavailable" in doc["error_message"]
    assert await _stream() == []

    # Sender retries; Redis is back. The event must not be swallowed as
    # a duplicate of the failed one.
    retried = await ingest_events([_event()], {}, received_at=NOW)
    assert retried is not None and retried.queued is True
    assert _raw_events.docs[0]["processing_status"] == "pending"
    assert len(await _stream()) == 1


async def test_empty_event_list_returns_none(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    assert await ingest_events([], {}, received_at=NOW) is None
    assert _raw_events.docs == []


async def test_multi_event_result_reports_counts(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    events = [_event("a"), _event("b"), _event("c")]
    await ingest_events([events[1]], {}, received_at=NOW)  # b pre-exists

    result = await ingest_events(events, {}, received_at=NOW)

    assert result is not None
    assert (result.queued_count, result.duplicate_count) == (2, 1)
    assert len(_raw_events.docs) == 3


def test_push_raw_payload_is_trimmed_to_the_events_own_commit() -> None:
    payload: dict[str, Any] = {
        "ref": "refs/heads/main",
        "repository": {"full_name": "acme/payments"},
        "commits": [
            {"id": "a1", "message": "one"},
            {"id": "b2", "message": "two"},
        ],
    }
    events = normalise_github_event("push", payload, received_at=NOW)
    trimmed = raw_payload_for(events[1], payload)
    assert trimmed["commits"] == [{"id": "b2", "message": "two"}]
    assert trimmed["ref"] == "refs/heads/main"
    assert len(payload["commits"]) == 2  # original untouched


def test_non_push_payload_is_stored_whole() -> None:
    payload = {"action": "opened", "x": 1}
    assert raw_payload_for(_event(), payload) is payload


async def test_check_duplicate_decisions(
    _raw_events: FakeRawEventsCollection,
) -> None:
    assert (await check_duplicate("nope")).decision is DedupDecision.NEW
    _raw_events.docs.append(
        {"_id": "1", "external_id": "x", "processing_status": "pending"}
    )
    assert (await check_duplicate("x")).decision is DedupDecision.DUPLICATE
    _raw_events.docs[0]["processing_status"] = "failed"
    result = await check_duplicate("x")
    assert result.decision is DedupDecision.REQUEUE and result.raw_event_id == "1"
    assert deduplication.DedupDecision.NEW.value == "new"
