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
from app.retrieval.graph_expansion import expand_from_items
from app.retrieval.node_properties import enrich_node_properties
from app.retrieval.results import item_id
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
# FACTUAL and EXPERTISE are included so multi-node evidence (relationship
# paths) reaches the LLM context and the hallucination guard (Step 3, v3-3).
_EXPANDED_TYPES = frozenset({"FACTUAL", "CAUSAL", "EXPERTISE", "COMPLEX"})


def query_type_name(qtype: Any) -> str:
    """The classifier's label as an upper-case string (it returns an enum)."""

    return str(getattr(qtype, "value", qtype)).upper()


async def _expanded_neighbours(fused: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """1-2 hop neighbours of the top fused results, as new items.

    Seeds may be any retrieval type, and a neighbour may be a Decision or a
    Source, not only a Concept: "why did we..." needs the Decision that
    caused the Concept, which Concept-only expansion never returned.
    """

    if not fused:
        return []

    seen = {item_id(item) for item in fused}
    expanded: list[dict[str, Any]] = []
    # Map of id -> existing item in fused, so expansion can enrich
    # properties (e.g. contradiction_count) of already-present nodes.
    existing_by_id = {item_id(item): item for item in fused}
    # Share the 10-item budget across all top seeds. The old loop let the
    # first seed use the whole budget, so a later seed such as JWT auth
    # never reached Arjun.
    for item in await expand_from_items(fused[:5], hops=2, max_results=10):
        if item["id"] in seen:
            # Merge expansion properties (contradiction_count etc.)
            # into the already-present fused item.
            existing = existing_by_id.get(item["id"])
            if existing is not None:
                merged_props = dict(existing.get("properties") or {})
                merged_props.update(item.get("properties") or {})
                existing["properties"] = merged_props
            continue
        seen.add(item["id"])
        expanded.append(item)
    return expanded


def _filter_values(
    filters: dict[str, str | None] | None,
) -> tuple[str | None, str | None, str | None, bool]:
    """Unpack the optional request filters and whether any is set."""

    date_from = (filters or {}).get("date_from")
    date_to = (filters or {}).get("date_to")
    source_type = (filters or {}).get("source_type")
    applied = any(value is not None for value in (date_from, date_to, source_type))
    return date_from, date_to, source_type, applied


async def _log_knowledge_gap(question: str) -> None:
    """Record an unanswered question as a Question node."""

    try:
        from datetime import UTC, datetime

        from app.graph.write_repository import create_question

        await create_question(
            text=question,
            asked_by="system",
            asked_at=datetime.now(UTC),
            source_external_id="retrieval-gap",
        )
    except Exception:
        logger.warning("retrieval.knowledge_gap_log_failed", exc_info=True)


def _apply_filters(
    fused: list[dict[str, Any]],
    now: datetime | None,
    date_from: str | None,
    date_to: str | None,
    source_type: str | None,
) -> list[dict[str, Any]]:
    """Apply temporal and source filters to fused results."""

    fused = filter_temporal(
        fused, now=now, date_from=date_from, date_to=date_to, source_type=source_type
    )
    return fused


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
    """Classify, search, fuse, expand and filter one question."""

    qtype = classify_query_type(question)
    simple = is_simple_query(question)
    bm25_results, vector_results = (
        await bm25_search(question, top_k=bm25_top_k),
        await vector_search(question, top_k=vector_top_k),
    )
    fused = fuse_rrf(bm25_results, vector_results, k=k_rrf)
    fused = await enrich_node_properties(fused)

    date_from, date_to, source_type, filters_applied = _filter_values(filters)
    type_name = query_type_name(qtype)
    temporal_applied = False
    if apply_temporal and type_name not in _HISTORICAL_TYPES:
        fused = filter_temporal(fused, now=now)
        fused = temporal_score_adjustment(fused, now=now)
        temporal_applied = True
    if filters_applied:
        fused = _apply_filters(fused, now, date_from, date_to, source_type)
    if type_name in _EXPANDED_TYPES and fused:
        fused = [*fused, *await _expanded_neighbours(fused)]
        if filters_applied:
            fused = _apply_filters(fused, now, date_from, date_to, source_type)

    # Knowledge gap logging: when nothing clears the relevance floor, record
    # the question as a Question node so unanswered questions are tracked.
    if not fused:
        await _log_knowledge_gap(question)

    return {
        "query_type": type_name,
        "fused_results": fused,
        "simple_query": simple,
        "temporal_score_adjustment_applied": temporal_applied,
        "filters_applied": filters_applied,
    }
