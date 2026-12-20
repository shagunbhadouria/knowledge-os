"""Tests for app/ingestion/stream_consumer.py against fakeredis, which
implements real XREADGROUP/XPENDING/XAUTOCLAIM semantics (delivery
counts, idle reclaim, NOGROUP). Handlers are fakes; the dead-letter path
runs the real repository over the in-memory raw_events fake."""

from __future__ import annotations

import asyncio

import pytest
from bson import ObjectId
from pymongo.errors import PyMongoError

from app.database import redis as redis_module
from app.ingestion.stream_consumer import Handler, StreamConsumer
from app.ingestion.testing_support import FakeRawEventsCollection
from app.shared.constants import (
    INGESTION_CONSUMER_GROUP,
    INGESTION_DEAD_LETTER_STREAM_NAME,
    INGESTION_MAX_DELIVERY_ATTEMPTS,
    INGESTION_STREAM_NAME,
)


def _consumer(handler: Handler, name: str | None = None) -> StreamConsumer:
    """Reclaim immediately (no INGESTION_RETRY_IDLE_MS wait) and block
    only 10ms per read so tests stay fast."""

    return StreamConsumer(
        name=name,
        handler=handler,
        retry_idle_ms=0,
        block_ms=10,
        reclaim_interval_s=0,
    )


@pytest.fixture
async def _streams(_fake_redis: None) -> None:
    await redis_module.ensure_streams()


async def _publish(raw_event_id: str = "r1", external_id: str = "ext-1") -> str:
    return str(
        await redis_module.get_client().xadd(
            INGESTION_STREAM_NAME,
            {
                "raw_event_id": raw_event_id,
                "external_id": external_id,
                "source_type": "slack",
            },
        )
    )


async def _pending_count() -> int:
    info = await redis_module.get_client().xpending(
        INGESTION_STREAM_NAME, INGESTION_CONSUMER_GROUP
    )
    return int(info["pending"])


async def _dead() -> list[dict[str, str]]:
    entries = await redis_module.get_client().xrange(INGESTION_DEAD_LETTER_STREAM_NAME)
    return [fields for _id, fields in entries]


class Recorder:
    """Handler fake: records calls, fails the first `fail_times`."""

    def __init__(self, fail_times: int = 0) -> None:
        self.calls: list[str] = []
        self._fail_times = fail_times

    async def __call__(self, raw_event_id: str) -> None:
        self.calls.append(raw_event_id)
        if len(self.calls) <= self._fail_times:
            raise RuntimeError("boom")


async def test_successful_message_is_handled_and_acknowledged(_streams: None) -> None:
    await _publish("r1")
    handler = Recorder()

    handled = await _consumer(handler).run_once()

    assert handled == 1 and handler.calls == ["r1"]
    assert await _pending_count() == 0
    assert await _dead() == []


async def test_idle_poll_handles_nothing(_streams: None) -> None:
    assert await _consumer(Recorder()).run_once() == 0


async def test_failed_message_stays_pending_then_retries_and_succeeds(
    _streams: None,
) -> None:
    await _publish("r1")
    handler = Recorder(fail_times=1)
    consumer = _consumer(handler)

    await consumer.run_once()
    assert await _pending_count() == 1  # not acked: will be retried

    await consumer.run_once()  # XAUTOCLAIM redelivers it
    assert handler.calls == ["r1", "r1"]
    assert await _pending_count() == 0
    assert await _dead() == []


async def test_message_is_dead_lettered_after_three_failed_attempts(
    _streams: None, _raw_events: FakeRawEventsCollection
) -> None:
    _raw_events.docs.append(
        {
            "_id": ObjectId(),
            "external_id": "ext-1",
            "processing_status": "pending",
            "error_message": None,
        }
    )
    await _publish("r1", "ext-1")
    handler = Recorder(fail_times=99)
    consumer = _consumer(handler)

    for _ in range(INGESTION_MAX_DELIVERY_ATTEMPTS + 2):
        await consumer.run_once()

    assert len(handler.calls) == INGESTION_MAX_DELIVERY_ATTEMPTS  # not 4+
    (dead,) = await _dead()
    assert dead["external_id"] == "ext-1" and dead["raw_event_id"] == "r1"
    assert dead["attempts"] == str(INGESTION_MAX_DELIVERY_ATTEMPTS)
    assert "boom" in dead["error"]
    assert await _pending_count() == 0  # acked: stops circulating
    assert _raw_events.docs[0]["processing_status"] == "failed"
    assert "boom" in _raw_events.docs[0]["error_message"]


async def test_message_without_raw_event_id_is_dead_lettered_immediately(
    _streams: None,
) -> None:
    await redis_module.get_client().xadd(INGESTION_STREAM_NAME, {"junk": "1"})
    handler = Recorder()

    await _consumer(handler).run_once()

    assert handler.calls == []
    assert len(await _dead()) == 1
    assert await _pending_count() == 0


async def test_abandoned_message_from_a_crashed_consumer_is_picked_up(
    _streams: None,
) -> None:
    """Consumer A reads the message then 'crashes' before XACK. Consumer
    B must reclaim and process it - the XACK-before-crash redelivery
    scenario the Phase 5 note warns about."""

    await _publish("r1")
    client = redis_module.get_client()
    await client.xreadgroup(
        INGESTION_CONSUMER_GROUP, "crashed-consumer", {INGESTION_STREAM_NAME: ">"}
    )
    assert await _pending_count() == 1
    handler = Recorder()

    await _consumer(handler, name="survivor").run_once()

    assert handler.calls == ["r1"]
    assert await _pending_count() == 0


async def test_poison_message_over_attempt_limit_is_dead_lettered_unprocessed(
    _streams: None, _raw_events: FakeRawEventsCollection
) -> None:
    """A message that already crashed consumers past the limit must be
    parked, not handed to the handler again."""

    await _publish("r1")
    client = redis_module.get_client()
    await client.xreadgroup(
        INGESTION_CONSUMER_GROUP, "c0", {INGESTION_STREAM_NAME: ">"}
    )
    for i in range(INGESTION_MAX_DELIVERY_ATTEMPTS):  # 1 delivery + 3 reclaims
        await client.xautoclaim(
            INGESTION_STREAM_NAME,
            INGESTION_CONSUMER_GROUP,
            f"c{i + 1}",
            min_idle_time=0,
        )
    handler = Recorder()

    await _consumer(handler).run_once()

    assert handler.calls == []
    (dead,) = await _dead()
    assert dead["error"] == "max attempts exceeded"
    assert await _pending_count() == 0


async def test_each_message_in_a_batch_is_handled_independently(
    _streams: None,
) -> None:
    for i in range(3):
        await _publish(f"r{i}", f"ext-{i}")
    handler = Recorder()

    handled = await _consumer(handler).run_once()

    assert handled == 3 and sorted(handler.calls) == ["r0", "r1", "r2"]


async def test_run_loop_processes_messages_and_stops_cleanly(
    _streams: None,
) -> None:
    await _publish("r1")
    handler = Recorder()
    stop = asyncio.Event()
    task = asyncio.create_task(_consumer(handler).run(stop))

    for _ in range(100):
        if handler.calls:
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    assert handler.calls == ["r1"]
    assert await _pending_count() == 0


async def test_run_loop_recreates_a_missing_consumer_group(_streams: None) -> None:
    client = redis_module.get_client()
    await client.xgroup_destroy(INGESTION_STREAM_NAME, INGESTION_CONSUMER_GROUP)
    await _publish("r1")
    handler = Recorder()
    stop = asyncio.Event()
    task = asyncio.create_task(_consumer(handler).run(stop))

    for _ in range(200):
        if handler.calls:
            break
        await asyncio.sleep(0.01)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    # Group recreated at id "0": the message published after the group
    # vanished is read, not lost.
    assert handler.calls == ["r1"]


async def test_mongo_error_in_a_handler_does_not_stop_the_consumer(
    _streams: None,
) -> None:
    await _publish("r1")
    calls: list[str] = []

    async def handler(raw_event_id: str) -> None:
        calls.append(raw_event_id)
        raise PyMongoError("mongo is down")

    handled = await _consumer(handler).run_once()

    assert handled == 1
    assert calls == ["r1"]
