"""Hybrid retrieval pipeline for Phase 7.

Modules:
  - bm25: Neo4j FULLTEXT BM25 search
  - vector: In-process vector search with cosine fallback (DEBT-008)
  - rrf: Reciprocal Rank Fusion
  - graph_expansion: Neo4j 1-2 hop graph expansion
  - temporal_filter: Temporal validity filtering
  - classifier: Rule-based query-type classifier

Exports the retrieval pipeline entry point: retrieve_and_fuse().
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.retrieval.bm25 import bm25_search, bm25_search_aliases
from app.retrieval.classifier import QueryType, classify_query_type, is_simple_query
from app.retrieval.rrf import fuse_rrf
from app.retrieval.temporal_filter import filter_temporal, temporal_score_adjustment
from app.retrieval.vector import vector_search, vector_search_with_fallback

__all__ = [
    "bm25_search",
    "bm25_search_aliases",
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
    """End-to-end Phase 7 retrieval: classify, search, fuse, filter.

    1. Classify the query type.
    2. Run BM25 and vector search in parallel.
    3. Fuse ranks via RRF.
    4. Apply temporal filtering if the query type supports it, and the
       caller's POST /query filters (Blueprint 2.4) in every case.
    5. Return the fused, filtered result set plus the detected query type.

    Args:
        filters: Optional {date_from?, date_to?, source_type?} from the
            request body. Before this, POST /query accepted filters and
            silently ignored them.

    Returns dict with keys:
        query_type: QueryType label
        fused_results: list of result dicts sorted by fused_score (desc)
        temporal_score_adjustment_applied: bool
        simple_query: bool (True if query type allows bypass)
        filters_applied: bool (True if any filter value reached the filter)
    """
    qtype = classify_query_type(question)
    simple = is_simple_query(question)

    # Run BM25 and vector search in parallel
    bm25_task = bm25_search(question, top_k=bm25_top_k)
    vector_task = vector_search(question, top_k=vector_top_k)
    bm25_results, vector_results = await bm25_task, await vector_task

    # Fuse via RRF
    fused = fuse_rrf(bm25_results, vector_results, k=k_rrf)

    date_from = (filters or {}).get("date_from")
    date_to = (filters or {}).get("date_to")
    source_type = (filters or {}).get("source_type")
    filters_applied = any(
        value is not None for value in (date_from, date_to, source_type)
    )

    # Apply temporal filtering for types that support it
    temporal_applied = False
    # qtype from classify_query_type is uppercase; ensure lowercase comparison
    if apply_temporal and qtype.lower() in ("causal", "temporal", "semantic"):
        fused = filter_temporal(
            fused,
            now=now,
            date_from=date_from,
            date_to=date_to,
            source_type=source_type,
        )
        fused = temporal_score_adjustment(fused, now=now)
        temporal_applied = True
    elif filters_applied:
        # Blueprint 2.4: POST /query filters must apply on every query type,
        # including FACTUAL queries, which the temporal branch above skips.
        fused = filter_temporal(
            fused,
            now=now,
            date_from=date_from,
            date_to=date_to,
            source_type=source_type,
        )

    return {
        "query_type": qtype,
        "fused_results": fused,
        "temporal_score_adjustment_applied": temporal_applied,
        "simple_query": simple,
        "filters_applied": filters_applied,
    }
