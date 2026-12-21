"""Delete only OmniRAG demo data and reseed the demo dataset.

Refuses to run unless NODE_ENV is development and --yes is passed. Prints
exactly what it will delete before any delete starts.

Deletes:
- Neo4j: nodes with OmniRAG labels (Source, Concept, Entity, Decision,
  Question, Contradiction) and their relationships.
- MongoDB: all documents in embeddings, raw_events and generated_documents.
- Redis: entries in the OmniRAG ingestion and dead-letter streams, and query:* cache.

Keeps: MongoDB users, auth/session data, Neo4j schema and indexes, and
unrelated data. Then runs the normal seed script (app.database.seeds.run).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.config import get_settings  # noqa: E402
from app.database.mongodb import (  # noqa: E402
    get_embeddings_collection,
    get_entity_merges_collection,
    get_entity_review_queue_collection,
    get_generated_documents_collection,
    get_raw_events_collection,
)
from app.database.neo4j import get_driver  # noqa: E402
from app.database.redis import ensure_streams, get_client  # noqa: E402
from app.database.seeds.run import run_seed  # noqa: E402
from app.shared.constants import (  # noqa: E402
    INGESTION_DEAD_LETTER_STREAM_NAME,
    INGESTION_STREAM_NAME,
)

NEO4J_LABELS = [
    "Source",
    "Concept",
    "Entity",
    "Decision",
    "Question",
    "Contradiction",
]
MONGO_COLLECTIONS = {
    "embeddings": get_embeddings_collection,
    "raw_events": get_raw_events_collection,
    "generated_documents": get_generated_documents_collection,
    "entity_merges": get_entity_merges_collection,
    "entity_review_queue": get_entity_review_queue_collection,
}
REDIS_STREAMS = [INGESTION_STREAM_NAME, INGESTION_DEAD_LETTER_STREAM_NAME]


def static_plan() -> dict[str, Any]:
    """Return the exact targets without reading any database."""

    return {
        "neo4j": {
            "labels": NEO4J_LABELS,
            "delete": "all nodes with these labels and their relationships",
        },
        "mongodb": {
            "collections": list(MONGO_COLLECTIONS),
            "delete": "all documents in these collections",
        },
        "redis": {
            "streams": REDIS_STREAMS,
            "delete": "all entries in these streams",
        },
        "kept": [
            "MongoDB users",
            "auth and session data",
            "Neo4j schema and indexes",
            "unrelated collections and nodes",
        ],
        "reseed": "app.database.seeds.run.run_seed",
    }


async def _neo4j_counts(driver: Any) -> tuple[int, int]:
    async with driver.session() as session:
        result = await session.run(
            "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $labels) "
            "RETURN count(n) AS nodes",
            labels=NEO4J_LABELS,
        )
        nodes = int((await result.single())["nodes"])
        result = await session.run(
            "MATCH (a)-[r]->(b) "
            "WHERE any(l IN labels(a) WHERE l IN $labels) "
            "OR any(l IN labels(b) WHERE l IN $labels) "
            "RETURN count(r) AS rels",
            labels=NEO4J_LABELS,
        )
        rels = int((await result.single())["rels"])
    return nodes, rels


async def _redis_count(name: str) -> int:
    from redis.exceptions import ResponseError

    try:
        return int(await get_client().xlen(name))
    except ResponseError:
        return 0


async def build_plan() -> dict[str, Any]:
    """Read current counts for every target."""

    driver = get_driver()
    nodes, rels = await _neo4j_counts(driver)
    mongo_counts = {}
    for name, getter in MONGO_COLLECTIONS.items():
        mongo_counts[name] = int(await getter().count_documents({}))
    redis_counts = {name: await _redis_count(name) for name in REDIS_STREAMS}
    return {
        "neo4j": {
            "labels": NEO4J_LABELS,
            "nodes": nodes,
            "relationships": rels,
        },
        "mongodb": {"collections": mongo_counts},
        "redis": {"streams": redis_counts},
        "kept": static_plan()["kept"],
        "reseed": static_plan()["reseed"],
    }


async def delete_data(plan: dict[str, Any]) -> None:
    """Delete exactly the records listed in the plan."""

    driver = get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $labels) " "DETACH DELETE n",
            labels=NEO4J_LABELS,
        )
    for name, getter in MONGO_COLLECTIONS.items():
        expected = plan["mongodb"]["collections"][name]
        result = await getter().delete_many({})
        if int(result.deleted_count) != expected:
            raise RuntimeError(
                f"{name}: planned {expected} documents, "
                f"deleted {result.deleted_count}"
            )
    for name in REDIS_STREAMS:
        await get_client().delete(name)
    # Clear query:* cache
    client = get_client()
    keys = [key async for key in client.scan_iter(match="query:*")]
    if keys:
        await client.delete(*keys)


def _refusal_reason(args: argparse.Namespace) -> str | None:
    if get_settings().node_env.strip().lower() != "development":
        return "NODE_ENV must be development."
    if not args.yes:
        return "The --yes flag is required."
    return None


async def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Delete ONLY OmniRAG demo data, then reseed it."
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm the delete. Required with NODE_ENV=development.",
    )
    args = parser.parse_args(argv)

    reason = _refusal_reason(args)
    if reason is not None:
        print("Refusing demo reset.")
        print(reason)
        print("It would delete ONLY:")
        print(json.dumps(static_plan(), indent=2))
        return 1

    plan = await build_plan()
    print("OmniRAG demo-reset will delete ONLY:")
    print(json.dumps(plan, indent=2))
    print("Deleting now...")
    await delete_data(plan)
    print("Reseeding demo dataset...")
    await run_seed()
    await ensure_streams()
    print(
        json.dumps(
            {
                "status": "ok",
                "completed_at": datetime.now(UTC).isoformat(),
                "reseeded": True,
            },
            indent=2,
        )
    )
    return 0


def main() -> None:
    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    main()
