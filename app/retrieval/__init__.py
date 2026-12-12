"""Hybrid retrieval pipeline for Phase 7.

Modules:
  - results: the one result shape every search returns
  - bm25: Neo4j FULLTEXT search over Concept, Decision and Source text
  - vector: in-process cosine search over the stored embeddings (DEBT-008)
  - rrf: Reciprocal Rank Fusion
  - graph_expansion: Neo4j 1-2 hop expansion
  - temporal_filter: temporal validity filtering

Exports the pipeline entry point: retrieve_and_fuse().
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.retrieval.bm25 import bm25_search
from app.retrieval.classifier import QueryType, classify_query_type, is_simple_query
from app.retrieval.graph_expansion import expand_graph
from app.retrieval.results import item_id, item_text, make_item
from app.retrieval.rrf import fuse_rrf
from app.retrieval.temporal_filter import filter_temporal, temporal_score_adjustment
from app.retrieval.vector import vector_search, vector_search_with_fallback
from app.shared.logger import get_logger

logger = get_logger(__name__)

__all__ = [
    "bm25_search",
    "classify_query_type",
    "is_simple_query",
    "QueryType",
    "fuse_rrf",
    "filter_temporal",
    "temporal_score_adjustment",
    "vector_search",
    "vector_search_with_fallback",
    "retrieve_and_fuse",
]

#: Query types whose answer needs history, so superseded nodes must stay.
_HISTORICAL_TYPES = frozenset({"TEMPORAL", "CAUSAL"})
#: Query types that benefit from 1-2 hop neighbours of the top results.
_EXPANDED_TYPES = frozenset({"CAUSAL", "COMPLEX"})


def query_type_name(qtype: Any) -> str:
    """The classifier's label as an upper-case string (it returns an enum)."""

    return str(getattr(qtype, "value", qtype)).upper()


async def _expanded_neighbours(fused: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """1-2 hop Concept neighbours of the top fused results, as new items."""

    seeds = [
        item_text(item)
        for item in fused[:5]
        if item.get("node_type") == "Concept" and item_text(item)
    ]
    if not seeds:
        return []

    seen = {item_id(item) for item in fused}
    expanded: list[dict[str, Any]] = []
    for neighbour in await expand_graph(seeds, hops=2, max_results=10):
        name = neighbour.get("name")
        if not isinstance(name, str) or not name:
            continue
        node_id = f"concept:{name}"
        if node_id in seen:
            continue
        seen.add(node_id)
        expanded.append(
            make_item(
                node_id=node_id,
                node_type="Concept",
                text=name,
                score=0.0,
                origin="graph",
                properties=neighbour,
            )
        )
    return expanded


async def retrieve_and_fuse(
    question: str,
    *,
    bm25_top_k: int = 10,
    vector_top_k: int = 10,
    k_rrf: int = 60,
    apply_temporal: bool = True,
    now: datetime | None = None,
    filters: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Classify, search, fuse, expand and filter one question.

    Temporal filtering applies to FACTUAL queries, which ask for the current
    state (Blueprint 8.2). TEMPORAL and CAUSAL queries ask about the past, so
    superseded nodes must stay in their result set.

    Args:
        filters: Optional {date_from?, date_to?, source_type?} from the
            request body. Applied on every query type.

    Returns dict with keys: query_type, fused_results, simple_query,
    temporal_score_adjustment_applied, filters_applied.
    """

    qtype = classify_query_type(question)
    simple = is_simple_query(question)

    bm25_results, vector_results = (
        await bm25_search(question, top_k=bm25_top_k),
        await vector_search(question, top_k=vector_top_k),
    )

    fused = fuse_rrf(bm25_results, vector_results, k=k_rrf)

    date_from = (filters or {}).get("date_from")
    date_to = (filters or {}).get("date_to")
    source_type = (filters or {}).get("source_type")
    filters_applied = any(
        value is not None for value in (date_from, date_to, source_type)
    )

    type_name = query_type_name(qtype)
    temporal_applied = False
    if apply_temporal and type_name not in _HISTORICAL_TYPES:
        fused = filter_temporal(fused, now=now)
        fused = temporal_score_adjustment(fused, now=now)
        temporal_applied = True

    if filters_applied:
        fused = filter_temporal(
            fused,
            now=now,
            date_from=date_from,
            date_to=date_to,
            source_type=source_type,
        )

    if type_name in _EXPANDED_TYPES and fused:
        fused = [*fused, *await _expanded_neighbours(fused)]

    return {
        "query_type": type_name,
        "fused_results": fused,
        "simple_query": simple,
        "temporal_score_adjustment_applied": temporal_applied,
        "filters_applied": filters_applied,
    }
