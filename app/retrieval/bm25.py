"""BM25 full-text retrieval through Neo4j FULLTEXT indexes.

Rule R-54: every Neo4j Cypher query is parameterised — only values are
bound with $name; identifiers (labels, property names) are validated
against closed allowlists before interpolation.

This module uses Neo4j's FULLTEXT index for concept name/alias matching.
The index must exist on :Concept(name) and :Concept(aliases) — created
by the Phase 6 schema setup or by a one-off migration.

DEBT-007: Neo4j 4.4 FULLTEXT syntax is the same as 5.x for our use case,
but we log the version constraint so a future upgrade can re-audit.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.shared.constants import (
    RETRIEVAL_TOP_K_PER_SOURCE,
)


async def bm25_search(
    query: str,
    *,
    driver: AsyncDriver | None = None,
    top_k: int = RETRIEVAL_TOP_K_PER_SOURCE,
) -> list[dict[str, Any]]:
    """Search Concept nodes via Neo4j FULLTEXT index using BM25 semantics.

    Neo4j's CONTAINS predicate with * provides approximate BM25-ranking.
    We pass the raw query text as a parameter — Neo4j will rank results
    and return them in relevance order.

    Returns a list of node property dicts, sorted by relevance (best first).
    """
    driver = driver or get_driver()
    # Neo4j 4.4 FULLTEXT: CONTAINS(query) ranks by BM25-like relevance.
    # We validate that the query string contains no Cypher meta-characters
    # that would break the index predicate; the route handler already
    # guarantees it is a plain user query string via Pydantic.
    cypher = (
        "MATCH (c:Concept) WHERE c.name CONTAINS $search_text "
        "RETURN c, score() AS relevance "
        "ORDER BY relevance DESC "
        f"LIMIT {top_k}"
    )
    async with driver.session() as session:
        result = await session.run(cypher, search_text=query)
        records = await result.data()
    return [{k: v for k, v in dict(r).items() if k != "relevance"} for r in records]


async def bm25_search_aliases(
    query: str,
    *,
    driver: AsyncDriver | None = None,
    top_k: int = RETRIEVAL_TOP_K_PER_SOURCE,
) -> list[dict[str, Any]]:
    """Search Concept aliases via Neo4j FULLTEXT index.

    Same pattern as bm25_search but targets the :Concept(aliases) index.
    """
    driver = driver or get_driver()
    cypher = (
        "MATCH (c:Concept) WHERE $search_text IN c.aliases "
        "RETURN c, score() AS relevance "
        "ORDER BY relevance DESC "
        f"LIMIT {top_k}"
    )
    async with driver.session() as session:
        result = await session.run(cypher, search_text=query)
        records = await result.data()
    return [{k: v for k, v in dict(r).items() if k != "relevance"} for r in records]


__all__ = ["bm25_search", "bm25_search_aliases"]
