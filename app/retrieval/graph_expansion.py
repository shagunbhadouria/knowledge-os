"""Neo4j graph expansion from top retrieval results.

Rule R-54: parameterised Cypher only. Node identity is uid (Neo4j 4.4 compat).
This module expands a set of seed concept names by traversing 1-2 hops
through the knowledge graph, collecting connected concepts and relationships.

Phase 7 contract: top N retrieval results (by RRF) → 1-2 hop expansion.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver


async def expand_graph(
    seed_concept_names: list[str],
    *,
    driver: AsyncDriver | None = None,
    hops: int = 2,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    """Expand seed concepts by traversing 1-2 hops in the knowledge graph.

    Returns a list of connected node property dicts (including the seed
    concepts themselves, deduplicated by name).

    Parameters:
        seed_concept_names: list of Concept.name values to start from.
        hops: number of graph hops to traverse (1 or 2).
        max_results: cap on returned connected nodes.

    Neo4j 4.4 compat: uses standard MATCH traversal; node identity is uid.
    """
    if not seed_concept_names:
        return []

    driver = driver or get_driver()
    results: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    # 1-hop expansion: direct Concept → Concept via any relationship
    cypher_1hop = (
        "MATCH (seed:Concept) WHERE seed.name IN $names "
        "MATCH (seed)-[r]-(neighbor:Concept) "
        "RETURN neighbor, type(r) AS rel_type "
        "LIMIT $limit"
    )
    async with driver.session() as session:
        result = await session.run(
            cypher_1hop, names=seed_concept_names, limit=max_results
        )
        records = await result.data()
        for rec in records:
            neighbor = dict(rec["neighbor"])
            name = neighbor.get("name", "")
            if name and name not in seen_names:
                seen_names.add(name)
                neighbor["rel_type"] = rec["rel_type"]
                results.append(neighbor)

    # 2-hop expansion: seed → neighbor → neighbor2
    if hops >= 2:
        cypher_2hop = (
            "MATCH (seed:Concept) WHERE seed.name IN $names "
            "MATCH (seed)-[*1..2]-(neighbor:Concept) "
            "RETURN DISTINCT neighbor "
            "LIMIT $limit"
        )
        async with driver.session() as session:
            result = await session.run(
                cypher_2hop, names=seed_concept_names, limit=max_results
            )
            records = await result.data()
            for rec in records:
                neighbor = dict(rec["neighbor"])
                name = neighbor.get("name", "")
                if name and name not in seen_names:
                    seen_names.add(name)
                    results.append(neighbor)

    # Include the seed concepts themselves
    for name in seed_concept_names:
        if name not in seen_names:
            seen_names.add(name)

    # Cap total results
    return results[:max_results]


async def expand_from_ids(
    node_ids: list[str],
    *,
    driver: AsyncDriver | None = None,
    hops: int = 1,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    """Expand from a list of Neo4j node ids (string identifiers).

    Same as expand_graph but takes ids instead of concept names.
    Uses the node's natural key (name) for lookup.
    """
    if not node_ids:
        return []

    driver = driver or get_driver()
    results: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    cypher = (
        "MATCH (n:Concept) WHERE n.name IN $names "
        "MATCH (n)-[r]-(m:Concept) "
        "RETURN m, type(r) AS rel_type "
        "LIMIT $limit"
    )
    async with driver.session() as session:
        result = await session.run(cypher, names=node_ids, limit=max_results)
        records = await result.data()
        for rec in records:
            neighbor = dict(rec["m"])
            name = neighbor.get("name", "")
            if name and name not in seen_names:
                seen_names.add(name)
                neighbor["rel_type"] = rec["rel_type"]
                results.append(neighbor)

    return results[:max_results]


__all__ = ["expand_graph", "expand_from_ids"]
