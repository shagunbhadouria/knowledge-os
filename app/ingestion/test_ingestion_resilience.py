"""Audit-pass tests: dependency outages, large-push fan-out, correlation
id propagation, state enum storage and LLM-call logging. Each guards a
defect found while auditing Phase 5 against the Blueprint and R-rules."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import structlog
from pymongo.errors import ServerSelectionTimeoutError
from redis.exceptions import ConnectionError as RedisConnectionError
from structlog.testing import capture_logs

from app.auth.jwt_service import issue_token_pair
from app.database import redis as redis_module
from app.database.mongo_repository import update_raw_event_processing_status
from app.ingestion import privacy_classifier
from app.ingestion.privacy_classifier import classify_privacy
from app.ingestion.service import ingest_events
from app.ingestion.stream_consumer import StreamConsumer
from app.ingestion.test_ingestion import _post_github, _push_body
from app.ingestion.testing_support import (
    FakeRawEventsCollection,
    github_signature,
)
from app.shared.constants import (
    INGESTION_BATCH_SIZE,
    INGESTION_RETRY_IDLE_MS,
    INGESTION_STREAM_NAME,
    OLLAMA_PRIVACY_TIMEOUT_SECONDS,
)
from app.shared.event_schema import ProcessingState, SourceType, UnifiedEvent
from app.shared.limiter import limiter
from app.testing_support import api_client

NOW = datetime(2026, 5, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    limiter.reset()


def _event(external_id: str) -> UnifiedEvent:
    return UnifiedEvent(
        source_type=SourceType.GITHUB,
        external_id=external_id,
        event_type="push_commit",
        content=f"content {external_id}",
        occurred_at=NOW,
    )


# ------------------------------------------------------- dependency outages


async def test_mongo_outage_during_webhook_is_a_503_envelope_not_a_500(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    outage = AsyncMock(side_effect=ServerSelectionTimeoutError("mongo down"))
    with patch("app.ingestion.service.insert_raw_event", new=outage):
        async with api_client() as client:
            response = await _post_github(client, _push_body("a1"))

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert "mongo" not in json.dumps(body).lower()  # no internals leaked (R-59)


async def test_mongo_outage_while_resolving_a_duplicate_is_also_503(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    async with api_client() as client:
        first = await _post_github(client, _push_body("a1"))
        assert first.status_code == 202
        outage = AsyncMock(side_effect=ServerSelectionTimeoutError("mongo down"))
        with patch(
            "app.ingestion.deduplication.find_raw_event_by_external_id", new=outage
        ):
            second = await _post_github(client, _push_body("a1"))

    assert second.status_code == 503
    assert second.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


async def test_mongo_outage_on_status_route_is_503(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    pair = await issue_token_pair("user-1", "default", "a@b.com")
    headers = {"Authorization": f"Bearer {pair.access_token}"}
    outage = AsyncMock(side_effect=ServerSelectionTimeoutError("down"))
    with patch("app.ingestion.handlers.find_raw_event_by_id", new=outage):
        async with api_client() as client:
            response = await client.get(
                "/api/v1/ingest/status/5f1d7f3a8b1c2d3e4f5a6b7c", headers=headers
            )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


# ------------------------------------------------------------ large pushes


async def test_large_push_is_fully_ingested(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    events = [_event(f"c{i}") for i in range(300)]

    result = await ingest_events(events, {}, received_at=NOW)

    assert result is not None and result.queued_count == 300
    assert len(_raw_events.docs) == 300
    assert await redis_module.get_client().xlen(INGESTION_STREAM_NAME) == 300


async def test_fanout_concurrency_is_bounded(
    _fake_redis: None,
    _raw_events: FakeRawEventsCollection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pins an independent limit (7) instead of reading the production
    constant, so removing or bypassing the semaphore is detectable."""

    monkeypatch.setattr("app.ingestion.service.INGESTION_FANOUT_CONCURRENCY", 7)
    in_flight = peak = 0
    real_insert = _raw_events.insert_one

    async def tracked_insert(doc: dict[str, Any]) -> Any:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.001)  # yield so overlap can actually happen
        try:
            return await real_insert(doc)
        finally:
            in_flight -= 1

    with patch.object(_raw_events, "insert_one", new=tracked_insert):
        await ingest_events([_event(f"c{i}") for i in range(100)], {}, received_at=NOW)

    assert 1 < peak <= 7
    assert len(_raw_events.docs) == 100


async def test_one_failing_event_does_not_strand_the_others(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    """If one event's publish fails, every OTHER event must still finish
    its own insert -> publish. A cancelled event would leave a stored
    but unpublished doc that a redelivery misreads as a duplicate."""

    client = redis_module.get_client()
    real_xadd = client.xadd

    async def flaky_xadd(name: str, fields: Any, *a: Any, **k: Any) -> Any:
        if fields["external_id"] == "c7":
            raise RedisConnectionError("down")
        return await real_xadd(name, fields, *a, **k)

    events = [_event(f"c{i}") for i in range(20)]
    with (
        patch.object(client, "xadd", new=flaky_xadd),
        pytest.raises(Exception) as caught,
    ):
        await ingest_events(events, {}, received_at=NOW)

    assert getattr(caught.value, "code", "") == "SERVICE_UNAVAILABLE"
    assert len(_raw_events.docs) == 20  # all stored
    by_id = {d["external_id"]: d for d in _raw_events.docs}
    assert by_id["c7"]["processing_status"] == "failed"
    assert await client.xlen(INGESTION_STREAM_NAME) == 19  # all but c7 published


# ------------------------------------------------------ correlation id (R-NEW)


async def test_request_correlation_id_reaches_the_stream_and_the_consumer_logs(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    await redis_module.ensure_streams()
    body = _push_body("a1")
    async with api_client() as client:
        response = await client.post(
            "/api/v1/ingest/github/webhook",
            content=body,
            headers={
                "X-Hub-Signature-256": github_signature(body),
                "X-GitHub-Event": "push",
                "X-Request-ID": "req-abc-123",
            },
        )
    assert response.status_code == 202
    (entry,) = await redis_module.get_client().xrange(INGESTION_STREAM_NAME)
    assert entry[1]["correlation_id"] == "req-abc-123"

    seen: list[Any] = []

    async def spy(raw_event_id: str) -> None:
        seen.append(structlog.contextvars.get_contextvars().get("correlation_id"))

    consumer = StreamConsumer(handler=spy, retry_idle_ms=0, block_ms=10)
    await consumer.run_once()

    assert seen == ["req-abc-123"]
    assert "correlation_id" not in structlog.contextvars.get_contextvars()  # unbound


async def test_consumer_falls_back_to_message_id_when_no_correlation_id(
    _fake_redis: None,
) -> None:
    await redis_module.ensure_streams()
    message_id = await redis_module.get_client().xadd(
        INGESTION_STREAM_NAME, {"raw_event_id": "r1", "external_id": "e1"}
    )
    seen: list[Any] = []

    async def spy(raw_event_id: str) -> None:
        seen.append(structlog.contextvars.get_contextvars().get("correlation_id"))

    await StreamConsumer(handler=spy, retry_idle_ms=0, block_ms=10).run_once()
    assert seen == [str(message_id)]


# ----------------------------------------------------------- retry invariant


def test_retry_idle_exceeds_worst_case_batch_time() -> None:
    """If another worker may reclaim a message while this worker is still
    queued on earlier ones, healthy events get duplicate deliveries and
    drift toward the dead-letter stream."""

    worst_case_batch_ms = INGESTION_BATCH_SIZE * OLLAMA_PRIVACY_TIMEOUT_SECONDS * 1000
    assert INGESTION_RETRY_IDLE_MS > worst_case_batch_ms


# ------------------------------------------------------------- state enum


async def test_processing_state_enum_is_stored_as_a_plain_string(
    _raw_events: FakeRawEventsCollection,
) -> None:
    _raw_events.docs.append({"external_id": "x", "processing_status": "pending"})

    await update_raw_event_processing_status("x", status=ProcessingState.FAILED)

    stored = _raw_events.docs[0]["processing_status"]
    assert stored == "failed" and type(stored) is str


def test_processing_state_values_match_the_blueprint_schema() -> None:
    assert {s.value for s in ProcessingState} == {
        "pending",
        "processed",
        "failed",
        "excluded_private",
    }


# ------------------------------------------------------- LLM call logging


async def test_ollama_call_is_logged_with_latency_but_never_the_content() -> None:
    secret_text = "totally confidential roadmap text"
    with (
        patch.object(
            privacy_classifier,
            "_ask_ollama",
            new=AsyncMock(return_value='{"privacy_level": "internal_knowledge"}'),
        ),
        capture_logs() as logs,
    ):
        await classify_privacy(secret_text)

    (entry,) = [log for log in logs if log["event"] == "privacy.ollama_call"]
    assert entry["model"] == "llama3"
    assert entry["input_chars"] == len(secret_text)
    assert entry["latency_ms"] >= 0 and entry["level"] == "internal_knowledge"
    assert secret_text not in json.dumps(logs)  # A09: no raw content in logs
