"""Load the committed eval corpus into the configured isolated stack."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

from app.database.mongodb import close_client, ensure_raw_events_indexes
from app.database.neo4j import close_driver
from app.database.redis import close_client as close_redis
from app.database.redis import ensure_streams
from app.database.schema import apply_schema
from app.database.seeds.run import run_seed
from app.ingestion.service import ingest_events
from app.ingestion.stream_consumer import StreamConsumer
from app.shared.event_schema import SourceType, UnifiedEvent
from tests.data.eval_corpus import EVENTS

from scripts.eval_corpus import live_node_counts


async def load_eval_corpus() -> dict[str, int]:
    """Seed and ingest the corpus; a reload changes nothing."""

    await apply_schema()
    await ensure_raw_events_indexes()
    await ensure_streams()
    await run_seed()

    events = [
        UnifiedEvent(
            source_type=SourceType(event.source_type),
            external_id=event.external_id,
            event_type=event.event_type,
            content=event.content,
            author=event.author,
            occurred_at=event.occurred_at,
            url=event.url,
            metadata=dict(event.metadata),
        )
        for event in EVENTS
    ]
    result = await ingest_events(
        events, {"source": "eval-corpus"}, received_at=datetime.now(UTC)
    )
    queued = result.queued_count if result is not None else 0
    if queued:
        consumer = StreamConsumer(retry_idle_ms=0, block_ms=10, reclaim_interval_s=0)
        handled = 0
        while handled < queued:
            count = await consumer.run_once()
            if count == 0:
                break
            handled += count
    return await live_node_counts()


async def _main() -> None:
    try:
        counts = await load_eval_corpus()
        print(json.dumps({"corpus_counts": counts}, sort_keys=True))
    finally:
        await close_redis()
        await close_client()
        await close_driver()


if __name__ == "__main__":
    asyncio.run(_main())
