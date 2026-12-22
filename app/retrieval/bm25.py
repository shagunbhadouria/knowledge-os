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

import re
from dataclasses import dataclass
from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.retrieval.results import make_item
from app.shared.constants import RETRIEVAL_MIN_SCORE, RETRIEVAL_TOP_K_PER_SOURCE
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

_TOKEN = re.compile(r"[a-z0-9]+")
_MIN_QUERY_TERM_LENGTH = 2

# English stop words plus question words. Lucene's default OR query matches
# any indexed token, so sending the whole question lets filler words such as
# "what", "is" and "the" match almost every document and rank long unrelated
# Sources above real matches. Only content words may drive BM25 matching.
_QUERY_STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because
    been before being below between both but by can could did do does done
    down during each few for from further had has have having he her here hers
    herself him himself his how i if in into is it its itself just know knows
    me might more most must my myself no nor not now of off on once only or
    other our ours ourselves out over own please same she should so some such
    tell than that the their theirs them themselves then there these they this
    those through to too under until up us very was we were what when where
    which while who whom whose why will with would you your yours yourself
    yourselves describe explain
    """.split()
)


def _lucene_escape(text: str) -> str:
    """Escape Lucene special characters before they reach the index."""

    return "".join("\\" + ch if ch in _LUCENE_SPECIAL else ch for ch in text)


def _query_terms(query: str) -> list[str]:
    """Content terms of a question, in order, without stop words."""

    terms: list[str] = []
    seen: set[str] = set()
    for match in _TOKEN.finditer(query.lower()):
        term = match.group(0)
        if (
            len(term) < _MIN_QUERY_TERM_LENGTH
            or term in _QUERY_STOPWORDS
            or term in seen
        ):
            continue
        seen.add(term)
        terms.append(term)
    return terms


def _shares_query_term(query_terms: set[str], item: dict[str, Any]) -> bool:
    """True when the result contains at least one non-stopword query term."""

    parts: list[str] = []
    text = item.get("text")
    if isinstance(text, str):
        parts.append(text)
    props = item.get("properties")
    if isinstance(props, dict):
        for value in props.values():
            if isinstance(value, str):
                parts.append(value)
            elif isinstance(value, list):
                parts.extend(part for part in value if isinstance(part, str))
    tokens: set[str] = set()
    for part in parts:
        tokens.update(_TOKEN.findall(part.lower()))
    return bool(query_terms & tokens)


def _record_item(record: dict[str, Any], target: _Target) -> dict[str, Any] | None:
    """One Neo4j record as a retrieval item, or None when it has no text/id."""

    properties = {
        key: (value.to_native() if hasattr(value, "to_native") else value)
        for key, value in record["n"].items()
    }
    text = properties.get(target.text_key)
    identifier = next(
        (str(properties[key]) for key in target.id_keys if properties.get(key)),
        "",
    )
    if not isinstance(text, str) or not text.strip():
        return None
    if not identifier and target.node_type == "Decision":
        identifier = decision_uid_for_statement(text)
    if not identifier:
        return None
    return make_item(
        node_id=f"{target.id_prefix}:{identifier}",
        node_type=target.node_type,
        text=text,
        score=record["relevance"],
        origin="bm25",
        properties=properties,
    )


async def bm25_search(
    query: str,
    *,
    driver: AsyncDriver | None = None,
    top_k: int = RETRIEVAL_TOP_K_PER_SOURCE,
) -> list[dict[str, Any]]:
    """Search every FULLTEXT index and return typed results, best first."""

    terms = _query_terms(query)
    if not terms:
        return []
    driver = driver or get_driver()
    escaped = " ".join(_lucene_escape(term) for term in terms)
    items: list[dict[str, Any]] = []

    async with driver.session() as session:
        for target in _TARGETS:
            result = await session.run(
                _CYPHER, index=target.index, search_text=escaped, top_k=top_k
            )
            for record in await result.data():
                item = _record_item(record, target)
                if item is not None:
                    items.append(item)

    term_set = set(terms)
    items = [
        item
        for item in items
        if item["score"] >= RETRIEVAL_MIN_SCORE and _shares_query_term(term_set, item)
    ]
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
