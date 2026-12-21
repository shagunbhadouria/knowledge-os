"""BM25 full-text retrieval over Neo4j FULLTEXT indexes.

Blueprint 2.3 creates a FULLTEXT index per searchable node text. The pipeline
queries all of them because "why did we move to MongoDB" is stated on a
Decision, and an event's wording lives on a Source — searching Concept names
alone found nothing for a question about a decision.

The old code called the non-existent index `concept_name_index` and swallowed
the error, so BM25 always returned []. There is no try/except here: a missing
index or an unreachable database is a real failure and must be seen.

Rule R-54: the Cypher is a constant. The index name and the search text are
bound parameters.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.retrieval.results import make_item
from app.shared.constants import RETRIEVAL_TOP_K_PER_SOURCE
from app.shared.node_ids import decision_uid_for_statement


@dataclass(frozen=True)
class _Target:
    """One FULLTEXT index and how to read a result node."""

    index: str
    node_type: str
    text_key: str
    id_keys: tuple[str, ...]
    id_prefix: str


# Seeded Decisions now carry a uid too. A Decision written before that fix
# still has none, so its id is derived from the statement instead of being
# the statement text (never a text id).
_TARGETS: tuple[_Target, ...] = (
    _Target("conceptSearch", "Concept", "name", ("name",), "concept"),
    _Target("decisionSearch", "Decision", "statement", ("uid",), "decision"),
    _Target("sourceSearch", "Source", "content_preview", ("external_id",), "source"),
)

_CYPHER = (
    "CALL db.index.fulltext.queryNodes($index, $search_text) "
    "YIELD node, score "
    "RETURN node AS n, score AS relevance "
    "ORDER BY score DESC LIMIT $top_k"
)

_LUCENE_SPECIAL = frozenset(r"\^$.*+?()|[]{}\"")


def _lucene_escape(text: str) -> str:
    """Escape Lucene special characters before they reach the index."""

    return "".join("\\" + ch if ch in _LUCENE_SPECIAL else ch for ch in text)


async def bm25_search(
    query: str,
    *,
    driver: AsyncDriver | None = None,
    top_k: int = RETRIEVAL_TOP_K_PER_SOURCE,
) -> list[dict[str, Any]]:
    """Search every FULLTEXT index and return typed results, best first."""

    driver = driver or get_driver()
    escaped = _lucene_escape(query)
    items: list[dict[str, Any]] = []

    async with driver.session() as session:
        for target in _TARGETS:
            result = await session.run(
                _CYPHER, index=target.index, search_text=escaped, top_k=top_k
            )
            for record in await result.data():
                properties = {
                    key: (value.to_native() if hasattr(value, "to_native") else value)
                    for key, value in record["n"].items()
                }
                text = properties.get(target.text_key)
                identifier = next(
                    (
                        str(properties[key])
                        for key in target.id_keys
                        if properties.get(key)
                    ),
                    "",
                )
                if not isinstance(text, str) or not text.strip():
                    continue
                if not identifier and target.node_type == "Decision":
                    identifier = decision_uid_for_statement(text)
                if not identifier:
                    continue
                items.append(
                    make_item(
                        node_id=f"{target.id_prefix}:{identifier}",
                        node_type=target.node_type,
                        text=text,
                        score=record["relevance"],
                        origin="bm25",
                        properties=properties,
                    )
                )

    items.sort(key=lambda item: item["score"], reverse=True)
    return items[:top_k]


async def bm25_search_aliases(
    query: str,
    *,
    driver: AsyncDriver | None = None,
    top_k: int = RETRIEVAL_TOP_K_PER_SOURCE,
) -> list[dict[str, Any]]:
    """Concept-name search for callers that want concepts only.

    `conceptSearch` already indexes `Concept.aliases`, so this is the same
    index without the Decision and Source matches.
    """

    results = await bm25_search(query, driver=driver, top_k=top_k)
    return [item for item in results if item["node_type"] == "Concept"]


__all__ = ["bm25_search", "bm25_search_aliases", "_lucene_escape"]
