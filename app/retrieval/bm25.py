"""BM25 full-text retrieval through Neo4j FULLTEXT indexes.

Rule R-54: every Neo4j Cypher query is parameterised — only values are
bound with $name; identifiers (labels, property names) are validated
against closed allowlists before interpolation.

This module uses Neo4j's FULLTEXT index for concept name/alias matching.
The index must exist on :Concept(name) and :Concept(aliases) — created
by the Phase 6 schema setup or by a one-off migration.

DEBT-008: Neo4j 4.4 fulltext query syntax uses CALL db.index.fulltext.queryNodes.
The ranked scores come from the YIELD clause. Lucene special characters
in the search text must be escaped before passing to the index.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.shared.constants import RETRIEVAL_TOP_K_PER_SOURCE

# ---------------------------------------------------------------------------
# Lucene escaping for Neo4j fulltext index queries
# ---------------------------------------------------------------------------

_LUCENE_SPECIAL = frozenset(r"\^$.*+?()|[]{}\"")


def _lucene_escape(text: str) -> str:
    """Escape Lucene special characters in a search string.

    Required before passing any user text to Neo4j's
    ``CALL db.index.fulltext.queryNodes``. Without escaping, characters
    like + | ? etc. change the query semantics.
    """
    if not text:
        return text
    result: list[str] = []
    for ch in text:
        if ch in _LUCENE_SPECIAL:
            result.append("\\" + ch)
        else:
            result.append(ch)
    return "".join(result)


async def bm25_search(
    query: str,
    *,
    driver: AsyncDriver | None = None,
    top_k: int = RETRIEVAL_TOP_K_PER_SOURCE,
) -> list[dict[str, Any]]:
    """Search Concept nodes via Neo4j FULLTEXT index using BM25 semantics.

    Uses ``CALL db.index.fulltext.queryNodes(index_name, search_text)`` which
    returns nodes with their BM25 relevance score. The index must exist on
    :Concept(name) — created by the Phase 6 schema setup or a one-off migration.

    Returns a list of node property dicts (each augmented with a ``relevance``
    field), sorted by relevance (best first).
    """
    driver = driver or get_driver()
    escaped = _lucene_escape(query)
    cypher = (
        "CALL db.index.fulltext.queryNodes('concept_name_index', $search_text) "
        "YIELD node, score "
        "RETURN node AS c, score AS relevance "
        "ORDER BY score DESC "
        "LIMIT $top_k"
    )
    try:
        async with driver.session() as session:
            result = await session.run(cypher, search_text=escaped, top_k=top_k)
            records = await result.data()
    except Exception:
        # Log and return empty rather than silently swallowing; callers
        # should handle a BM25 miss gracefully (Phase 7 retrieval path).
        logger = __import__("logging").getLogger(__name__)
        logger.warning("bm25_search_failed: %s", query[:60])
        records = []
    return [{**dict(r.get("c", r)), "relevance": r.get("relevance")} for r in records]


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
    escaped = _lucene_escape(query)
    cypher = (
        "CALL db.index.fulltext.queryNodes('concept_aliases_index', $search_text) "
        "YIELD node, score "
        "RETURN node AS c, score AS relevance "
        "ORDER BY score DESC "
        "LIMIT $top_k"
    )
    try:
        async with driver.session() as session:
            result = await session.run(cypher, search_text=escaped, top_k=top_k)
            records = await result.data()
    except Exception:
        logger = __import__("logging").getLogger(__name__)
        logger.warning("bm25_search_aliases_failed", query=query[:60])
        records = []
    return [{**dict(r.get("c", r)), "relevance": r.get("relevance")} for r in records]


__all__ = ["bm25_search", "bm25_search_aliases", "_lucene_escape"]
