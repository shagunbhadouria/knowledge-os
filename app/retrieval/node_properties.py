"""Merge live Neo4j node properties into retrieval items.

BM25 items already carry full Neo4j properties, but vector items are built
from MongoDB embeddings and only carry embedding metadata. Graph-derived
fields such as ``contradiction_count`` and ``source_count`` therefore
disappear when a node is found by vector search and graph expansion does
not return that same node within its result budget. Fetching properties
for every fused item keeps confidence scoring tied to the live graph.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver

# One fixed Cypher query per id prefix. The label and key property are
# constants; ids are a bound parameter (Rule R-54).
_PROPERTY_QUERIES: dict[str, str] = {
    "concept": (
        "MATCH (n:Concept) WHERE n.name IN $values "
        "RETURN n.name AS value, properties(n) AS props"
    ),
    "decision": (
        "MATCH (n:Decision) WHERE n.uid IN $values "
        "RETURN n.uid AS value, properties(n) AS props"
    ),
    "source": (
        "MATCH (n:Source) WHERE n.external_id IN $values "
        "RETURN n.external_id AS value, properties(n) AS props"
    ),
}


def _native(value: Any) -> Any:
    """Convert neo4j temporal wrappers to plain Python values."""

    return value.to_native() if hasattr(value, "to_native") else value


def _split_id(node_id: str) -> tuple[str, str] | None:
    prefix, sep, value = node_id.partition(":")
    if not sep or not value or prefix not in _PROPERTY_QUERIES:
        return None
    return prefix, value


async def enrich_node_properties(
    items: list[dict[str, Any]],
    *,
    driver: AsyncDriver | None = None,
) -> list[dict[str, Any]]:
    """Merge each item's live Neo4j properties into its properties bag."""

    if not items:
        return items
    grouped: dict[str, set[str]] = {}
    for item in items:
        split = _split_id(str(item.get("id", "")))
        if split is not None:
            grouped.setdefault(split[0], set()).add(split[1])
    if not grouped:
        return items
    driver = driver or get_driver()
    by_id: dict[str, dict[str, Any]] = {}
    async with driver.session() as session:
        for prefix, values in grouped.items():
            result = await session.run(_PROPERTY_QUERIES[prefix], values=sorted(values))
            for record in await result.data():
                value = record.get("value")
                props = record.get("props")
                if isinstance(value, str) and isinstance(props, dict):
                    by_id[f"{prefix}:{value}"] = {
                        key: _native(val) for key, val in props.items()
                    }
    for item in items:
        live = by_id.get(str(item.get("id", "")))
        if live is None:
            continue
        bag = dict(item.get("properties") or {})
        bag.update(live)
        item["properties"] = bag
    return items


__all__ = ["enrich_node_properties"]
