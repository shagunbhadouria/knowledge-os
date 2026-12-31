"""Non-destructive backfill: mark six unvetted file chunks.

The Ollama privacy classifier timed out while these six chunks were
ingested, so their privacy level came from the keyword layer only and no
unvetted marker was stored. This script sets the marker; it deletes
nothing and changes no other field.

Target: file:60dc48eab23925fc64e71a737222d35b7e2b7315fe152a3059db274ba08f7216
chunks 1, 7, 11, 12, 13, 15.

Default is dry-run (prints planned changes). Pass --apply to write.
Run it yourself only after review:

    .venv/bin/python scripts/backfill_unvetted_chunks.py
    .venv/bin/python scripts/backfill_unvetted_chunks.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
from typing import Any

from app.database.mongodb import (
    get_embeddings_collection,
    get_raw_events_collection,
)
from app.database.neo4j import close_driver, get_driver

FILE_PREFIX = "file:60dc48eab23925fc64e71a737222d35b7e2b7315fe152a3059db274ba08f7216:"
TARGET_CHUNKS = (1, 7, 11, 12, 13, 15)
TARGET_IDS = [f"{FILE_PREFIX}{index}" for index in TARGET_CHUNKS]


def _label_for_node(node_id: str) -> tuple[str, str] | None:
    """(label, key_property) for a node id produced by the writer."""

    if node_id.startswith("concept:"):
        return ("Concept", "name")
    if node_id.startswith("entity:"):
        return ("Entity", "canonical_name")
    if node_id.startswith("decision:"):
        return ("Decision", "uid")
    if node_id.startswith("source:"):
        return ("Source", "external_id")
    return None


async def run(apply: bool) -> dict[str, Any]:
    raw_events = get_raw_events_collection()
    embeddings = get_embeddings_collection()
    driver = get_driver()

    raw_docs = [
        doc async for doc in raw_events.find({"external_id": {"$in": TARGET_IDS}})
    ]
    found_ids = {str(doc["external_id"]) for doc in raw_docs}
    missing = [
        external_id for external_id in TARGET_IDS if external_id not in found_ids
    ]

    # Map every graph node id to the external_ids whose events produced it.
    node_sources: dict[str, set[str]] = {}
    async for doc in raw_events.find({}, {"external_id": 1, "neo4j_node_ids": 1}):
        external_id = str(doc.get("external_id", ""))
        for node_id in doc.get("neo4j_node_ids") or []:
            node_sources.setdefault(str(node_id), set()).add(external_id)

    derived_only: list[str] = []
    for node_id, sources in node_sources.items():
        if node_id.startswith("source:"):
            continue
        if sources and sources.issubset(set(TARGET_IDS)):
            derived_only.append(node_id)

    embedding_filter = {
        "$or": [
            {"raw_event_id": {"$in": TARGET_IDS}},
            {"neo4j_node_id": {"$in": [f"source:{i}" for i in TARGET_IDS]}},
        ]
    }
    embedding_count = await embeddings.count_documents(embedding_filter)

    plan = {
        "target_ids": TARGET_IDS,
        "raw_events_matched": len(raw_docs),
        "missing_raw_events": missing,
        "source_nodes": len(TARGET_IDS) - len(missing),
        "embeddings": embedding_count,
        "derived_only_nodes": derived_only,
        "apply": apply,
    }
    if not apply:
        return plan

    if raw_docs:
        await raw_events.update_many(
            {"external_id": {"$in": TARGET_IDS}}, {"$set": {"unvetted": True}}
        )
    await embeddings.update_many(embedding_filter, {"$set": {"unvetted": True}})

    async with driver.session() as session:
        for external_id in TARGET_IDS:
            await session.run(
                "MATCH (s:Source {external_id: $external_id}) " "SET s.unvetted = true",
                external_id=external_id,
            )
        for node_id in derived_only:
            resolved = _label_for_node(node_id)
            if resolved is None:
                continue
            label, key_property = resolved
            key_value = node_id.split(":", 1)[1]
            await session.run(
                f"MATCH (n:{label} {{{key_property}: $key_value}}) "
                "SET n.unvetted = true",
                key_value=key_value,
            )
    await close_driver()
    return plan


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write the marker")
    args = parser.parse_args()
    plan = asyncio.run(run(args.apply))
    for key, value in plan.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
