"""Redis Streams consumer for asynchronous ingestion (Blueprint 2.7).

XREADGROUP reads new messages for the 'omnirag-workers' group.
Messages whose handler fails are left un-acknowledged; XAUTOCLAIM
re-delivers them once idle (INGESTION_RETRY_IDLE_MS), which also
rescues messages from a consumer that crashed before XACK. After
INGESTION_MAX_DELIVERY_ATTEMPTS deliveries a message is moved to the
dead-letter stream, its raw_events document is marked failed, and it is
acknowledged so it stops circulating.

Delivery count comes from Redis itself (XPENDING times_delivered), so
retry state survives consumer restarts - no in-memory counters.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError, ResponseError

from app.database import redis as redis_module
from app.database.mongo_repository import update_raw_event_processing_status
from app.ingestion.pipeline import process_raw_event
from app.shared.constants import (
    INGESTION_BATCH_SIZE,
    INGESTION_CONSUMER_GROUP,
    INGESTION_DEAD_LETTER_STREAM_NAME,
    INGESTION_ERROR_BACKOFF_SECONDS,
    INGESTION_ERROR_MESSAGE_MAX_CHARS,
    INGESTION_MAX_DELIVERY_ATTEMPTS,
    INGESTION_READ_BLOCK_MS,
    INGESTION_RECLAIM_INTERVAL_S,
    INGESTION_RETRY_IDLE_MS,
    INGESTION_STREAM_NAME,
    INGESTION_STREAM_TRIM_MAX_AGE_SECONDS,
)
from app.shared.event_schema import ProcessingState
from app.shared.logger import get_logger
from app.shared.redis_metrics import record_redis_command

logger = get_logger(__name__)

Handler = Callable[[str], Awaitable[object]]
Message = tuple[str, dict[str, str]]


def make_consumer_name() -> str:
    """Unique per process so XAUTOCLAIM can tell consumers apart."""

    return f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"


class StreamConsumer:
    """One consumer in the 'omnirag-workers' group."""

    def __init__(
        self,
        *,
        name: str | None = None,
        handler: Handler = process_raw_event,
        retry_idle_ms: int = INGESTION_RETRY_IDLE_MS,
        block_ms: int = INGESTION_READ_BLOCK_MS,
        reclaim_interval_s: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name or make_consumer_name()
        self._handler = handler
        self._retry_idle_ms = retry_idle_ms
        self._block_ms = block_ms
        if reclaim_interval_s is None:
            reclaim_interval_s = float(INGESTION_RECLAIM_INTERVAL_S)
        self._reclaim_interval_s = float(reclaim_interval_s)
        self._clock = clock
        self._last_reclaim = clock()

    async def _deliveries(self, message_id: str) -> int:
        """How many times Redis has delivered this message (>=1)."""

        record_redis_command("xpending_range")
        rows = await redis_module.get_client().xpending_range(
            INGESTION_STREAM_NAME,
            INGESTION_CONSUMER_GROUP,
            min=message_id,
            max=message_id,
            count=1,
        )
        return int(rows[0]["times_delivered"]) if rows else 1

    async def _dead_letter(
        self, message_id: str, fields: dict[str, str], reason: str, attempts: int
    ) -> None:
        """DLQ entry -> mark raw event failed -> XACK (in that order: a
        crash in between re-dead-letters, it never loses the event)."""

        client = redis_module.get_client()
        reason = reason[:INGESTION_ERROR_MESSAGE_MAX_CHARS]
        record_redis_command("xadd")
        await client.xadd(
            INGESTION_DEAD_LETTER_STREAM_NAME,
            {
                "original_message_id": message_id,
                "raw_event_id": fields.get("raw_event_id", ""),
                "external_id": fields.get("external_id", ""),
                "source_type": fields.get("source_type", ""),
                "correlation_id": fields.get("correlation_id", ""),
                "error": reason,
                "attempts": str(attempts),
            },
        )
        external_id = fields.get("external_id")
        if external_id:
            found = await update_raw_event_processing_status(
                external_id, status=ProcessingState.FAILED, error_message=reason
            )
            if not found:
                logger.error(
                    "ingest.dead_letter_raw_event_missing", external_id=external_id
                )
        record_redis_command("xack")
        await client.xack(INGESTION_STREAM_NAME, INGESTION_CONSUMER_GROUP, message_id)
        logger.error("ingest.dead_lettered", message_id=message_id, attempts=attempts)

    async def _handle(self, message_id: str, fields: dict[str, str]) -> None:
        """Handle one message with the producing request's correlation_id
        (or the message id if none) bound to every log line (R-NEW)."""

        structlog.contextvars.bind_contextvars(
            correlation_id=fields.get("correlation_id") or message_id
        )
        try:
            await self._handle_bound(message_id, fields)
        finally:
            structlog.contextvars.unbind_contextvars("correlation_id")

    async def _handle_bound(self, message_id: str, fields: dict[str, str]) -> None:
        raw_event_id = fields.get("raw_event_id")
        if not raw_event_id:
            await self._dead_letter(message_id, fields, "malformed message", 1)
            return
        attempts = await self._deliveries(message_id)
        if attempts > INGESTION_MAX_DELIVERY_ATTEMPTS:
            await self._dead_letter(
                message_id, fields, "max attempts exceeded", attempts
            )
            return
        try:
            await self._handler(raw_event_id)
        except Exception as exc:  # noqa: BLE001 - any handler failure => retry/DLQ
            logger.warning(
                "ingest.handler_failed",
                message_id=message_id,
                attempts=attempts,
                exc_info=True,
            )
            if attempts >= INGESTION_MAX_DELIVERY_ATTEMPTS:
                await self._dead_letter(message_id, fields, repr(exc), attempts)
            return
        record_redis_command("xack")
        await redis_module.get_client().xack(
            INGESTION_STREAM_NAME, INGESTION_CONSUMER_GROUP, message_id
        )

    async def _reclaim(self) -> list[Message]:
        """Messages idle past the retry threshold (failed or abandoned)."""

        record_redis_command("xautoclaim")
        reply: Any = await redis_module.get_client().xautoclaim(
            INGESTION_STREAM_NAME,
            INGESTION_CONSUMER_GROUP,
            self.name,
            min_idle_time=self._retry_idle_ms,
            start_id="0-0",
            count=INGESTION_BATCH_SIZE,
        )
        return [(mid, fields) for mid, fields in reply[1] if fields is not None]

    async def _read_new(self) -> list[Message]:
        record_redis_command("xreadgroup")
        reply: Any = await redis_module.get_client().xreadgroup(
            INGESTION_CONSUMER_GROUP,
            self.name,
            {INGESTION_STREAM_NAME: ">"},
            count=INGESTION_BATCH_SIZE,
            block=self._block_ms,
        )
        return [
            (mid, fields) for _stream, items in reply or [] for mid, fields in items
        ]

    async def trim_stream(self) -> None:
        """Trim the stream to remove entries older than the configured age.

        Uses XTRIM MINID by age to remove entries older than
        INGESTION_STREAM_TRIM_MAX_AGE_SECONDS. This prevents unbounded
        stream growth (Phase 10 tech debt fix).
        """

        client = redis_module.get_client()
        cutoff_ms = int((time.time() - INGESTION_STREAM_TRIM_MAX_AGE_SECONDS) * 1000)
        try:
            record_redis_command("xtrim")
            await client.xtrim(
                INGESTION_STREAM_NAME,
                minid=f"{cutoff_ms}-0",
                approximate=True,
            )
        except (RedisError, OSError) as exc:
            logger.warning("ingest.stream_trim_failed", error=str(exc))

    def _reclaim_due(self, now: float) -> bool:
        """True when the reclaim/trim interval has elapsed."""

        if self._reclaim_interval_s <= 0:
            return True
        return now - self._last_reclaim >= self._reclaim_interval_s

    async def run_once(self) -> int:
        """One poll: reclaim on interval, read new, trim on interval."""

        now = self._clock()
        due = self._reclaim_due(now)
        if due:
            self._last_reclaim = now
        try:
            messages: list[Message] = []
            if due:
                messages.extend(await self._reclaim())
            messages.extend(await self._read_new())
        except PyMongoError as exc:
            logger.error("ingest.mongo_error", error=str(exc), exc_info=True)
            return 0
        for message_id, fields in messages:
            try:
                await self._handle(message_id, fields)
            except PyMongoError as exc:
                logger.error("ingest.mongo_error", error=str(exc), exc_info=True)
        if due:
            try:
                await self.trim_stream()
            except PyMongoError as exc:
                logger.error("ingest.mongo_error", error=str(exc), exc_info=True)
        return len(messages)

    async def run(self, stop: asyncio.Event) -> None:
        """Poll until `stop` is set. Redis/Mongo outages are logged and
        retried with backoff - the loop never dies on a transient fault
        (Blueprint 2.6)."""

        logger.info("ingest.consumer_started", consumer=self.name)
        while not stop.is_set():
            try:
                await self.run_once()
                # Explicit yield point: never let the loop hog the
                # event loop if a poll returns without real I/O.
                await asyncio.sleep(0)
            except ResponseError as exc:
                if "NOGROUP" in str(exc):
                    await redis_module.ensure_streams()
                else:
                    await self._backoff(stop, exc)
            except (RedisError, OSError, PyMongoError) as exc:
                await self._backoff(stop, exc)
        logger.info("ingest.consumer_stopped", consumer=self.name)

    async def _backoff(self, stop: asyncio.Event, exc: Exception) -> None:
        logger.error("ingest.consumer_error", error=str(exc))
        try:
            await asyncio.wait_for(stop.wait(), timeout=INGESTION_ERROR_BACKOFF_SECONDS)
        except TimeoutError:
            pass
