"""DEP-1: Redis polling budget tests (fake Redis, no real network)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

import pytest
from structlog.testing import capture_logs

from app.database import redis as redis_module
from app.ingestion.stream_consumer import StreamConsumer
from app.shared.constants import (
    INGESTION_READ_BLOCK_MS,
    INGESTION_RECLAIM_INTERVAL_S,
    INGESTION_STREAM_NAME,
)
from app.shared.redis_metrics import RedisCommandCounter


async def _publish(raw_event_id: str = "r1") -> None:
    await redis_module.get_client().xadd(
        INGESTION_STREAM_NAME, {"raw_event_id": raw_event_id}
    )


async def test_idle_poll_issues_at_most_one_redis_command(
    _fake_redis: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await redis_module.ensure_streams()
    client = redis_module.get_client()
    calls: list[str] = []
    for name in ("xreadgroup", "xautoclaim", "xtrim"):
        real = getattr(client, name)

        async def spy(
            *args: Any, _name: str = name, _real: Any = real, **kwargs: Any
        ) -> Any:
            calls.append(_name)
            return await _real(*args, **kwargs)

        monkeypatch.setattr(client, name, spy)

    handled = await StreamConsumer(handler=_recorder(), block_ms=1).run_once()

    assert handled == 0
    assert calls == ["xreadgroup"]
    assert len(calls) <= 1


async def test_reclaim_runs_on_its_interval_only(
    _fake_redis: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert INGESTION_RECLAIM_INTERVAL_S == 60
    await redis_module.ensure_streams()
    client = redis_module.get_client()
    reclaims: list[int] = []
    real = client.xautoclaim

    async def spy(*args: Any, **kwargs: Any) -> Any:
        reclaims.append(1)
        return await real(*args, **kwargs)

    monkeypatch.setattr(client, "xautoclaim", spy)
    now = [1000.0]
    consumer = StreamConsumer(
        handler=_recorder(),
        retry_idle_ms=0,
        block_ms=1,
        reclaim_interval_s=60,
        clock=lambda: now[0],
    )

    await consumer.run_once()
    assert reclaims == []
    now[0] += 30
    await consumer.run_once()
    assert reclaims == []
    now[0] += 30
    await consumer.run_once()
    assert len(reclaims) == 1
    now[0] += 1
    await consumer.run_once()
    assert len(reclaims) == 1


async def test_new_message_is_handled_within_one_second(
    _fake_redis: None,
) -> None:
    assert INGESTION_READ_BLOCK_MS == 30_000
    await redis_module.ensure_streams()
    handled: list[str] = []

    async def handler(raw_event_id: str) -> None:
        handled.append(raw_event_id)

    consumer = StreamConsumer(handler=handler)
    task = asyncio.create_task(consumer.run(asyncio.Event()))
    try:
        await asyncio.sleep(0.1)
        started = time.monotonic()
        await _publish("fast-1")
        for _ in range(100):
            if handled:
                break
            await asyncio.sleep(0.01)
        elapsed = time.monotonic() - started
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    assert handled == ["fast-1"]
    assert elapsed < 1.0


def test_command_counter_logs_commands_per_minute() -> None:
    now = [0.0]
    counter = RedisCommandCounter(window_seconds=60.0, now=lambda: now[0])
    with capture_logs() as logs:
        counter.record("xreadgroup")
        counter.record("xreadgroup")
        assert [
            log for log in logs if log["event"] == "redis.commands_per_minute"
        ] == []
        now[0] = 61.0
        counter.record("xreadgroup")
        now[0] = 122.0
        counter.record("xtrim")
    entries = [log for log in logs if log["event"] == "redis.commands_per_minute"]
    assert len(entries) == 2
    assert entries[0]["commands_per_minute"] == 2
    assert entries[0]["by_command"] == {"xreadgroup": 2}
    assert entries[1]["commands_per_minute"] == 1
    assert entries[1]["by_command"] == {"xreadgroup": 1}


def _recorder() -> Callable[[str], Awaitable[None]]:
    async def handler(raw_event_id: str) -> None:
        return None

    return handler
