"""Start/stop the ingestion consumer with the FastAPI app (Blueprint
3.1 server.py: 'starts stream consumers on FastAPI startup').

Startup never raises: a Mongo or Redis outage at boot must not crash
the API (Blueprint 2.6). Bootstrap (unique index + stream/group
creation) is retried in the background until it succeeds, then the
consumer loop starts.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from app.database import mongodb
from app.database import redis as redis_module
from app.ingestion.stream_consumer import StreamConsumer
from app.shared.constants import (
    INGESTION_ERROR_BACKOFF_SECONDS,
    INGESTION_SHUTDOWN_TIMEOUT_SECONDS,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)


@dataclass
class IngestionRuntime:
    task: asyncio.Task[None]
    stop: asyncio.Event


async def _bootstrap(stop: asyncio.Event) -> bool:
    """Retry index + stream setup until it works or shutdown starts."""

    while not stop.is_set():
        try:
            await mongodb.ensure_raw_events_indexes()
            await redis_module.ensure_streams()
            return True
        except Exception as exc:  # noqa: BLE001 - boot must survive outages
            logger.error("ingest.bootstrap_failed", error=str(exc))
            try:
                await asyncio.wait_for(
                    stop.wait(), timeout=INGESTION_ERROR_BACKOFF_SECONDS
                )
            except TimeoutError:
                pass
    return False


async def _run(stop: asyncio.Event) -> None:
    if await _bootstrap(stop):
        await StreamConsumer().run(stop)


def start_ingestion() -> IngestionRuntime:
    """Spawn the bootstrap + consumer task. Call inside a running loop."""

    stop = asyncio.Event()
    return IngestionRuntime(task=asyncio.create_task(_run(stop)), stop=stop)


async def stop_ingestion(runtime: IngestionRuntime) -> None:
    """Signal stop, wait briefly for a clean exit, then cancel."""

    runtime.stop.set()
    try:
        await asyncio.wait_for(runtime.task, timeout=INGESTION_SHUTDOWN_TIMEOUT_SECONDS)
    except (TimeoutError, asyncio.CancelledError):
        runtime.task.cancel()
