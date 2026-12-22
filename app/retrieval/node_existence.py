"""Drop retrieval items whose Neo4j node no longer exists.

Embeddings live in MongoDB and can outlive the Neo4j node they describe
(for example after a graph rebuild or a node delete). A vector hit for a
missing node must never reach the answer as a citation, so each hit's
node id is checked against Neo4j; missing ones are dropped and logged.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.shared.logger import get_logger

logger = get_logger(__name__)

# One constant Cypher query per id prefix. Rule R-54: the label is a fixed
# string and the ids are a bound parameter.
_EXISTENCE_QUERIES: dict[str, str] = {
    "concept": "MATCH (n:Concept) WHERE n.name IN $values RETURN n.name AS value",
    "decision": "MATCH (n:Decision) WHERE n.uid IN $values RETURN n.uid AS value",
    "source": (
        "MATCH (n:Source) WHERE n.external_id IN $values "
        "RETURN n.external_id AS value"
    ),
}


def _split_id(node_id: str) -> tuple[str, str] | None:
    prefix, sep, value = node_id.partition(":")
    if not sep or not value or prefix not in _EXISTENCE_QUERIES:
        return None
    return prefix, value


async def _existing_ids(ids: set[str], driver: AsyncDriver) -> set[str]:
    """Return the subset of `ids` whose Neo4j node still exists."""

    grouped: dict[str, list[str]] = {}
    for node_id in ids:
        split = _split_id(node_id)
        if split is not None:
            grouped.setdefault(split[0], []).append(split[1])
    existing: set[str] = set()
    if not grouped:
        return existing
    async with driver.session() as session:
        for prefix, values in grouped.items():
            result = await session.run(_EXISTENCE_QUERIES[prefix], values=values)
            for record in await result.data():
                value = record.get("value")
                if isinstance(value, str):
                    existing.add(f"{prefix}:{value}")
    return existing


async def drop_missing_nodes(
    items: list[dict[str, Any]],
    *,
    driver: AsyncDriver | None = None,
) -> list[dict[str, Any]]:
    """Keep only items whose Neo4j node exists; log every dropped one."""

    if not items:
        return items
    driver = driver or get_driver()
    existing = await _existing_ids({str(item.get("id", "")) for item in items}, driver)
    kept: list[dict[str, Any]] = []
    for item in items:
        node_id = str(item.get("id", ""))
        if node_id in existing:
            kept.append(item)
        else:
            logger.warning("retrieval.vector_orphan_dropped", node_id=node_id)
    return kept


__all__ = ["drop_missing_nodes"]
