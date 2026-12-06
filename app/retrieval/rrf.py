"""Reciprocal Rank Fusion (RRF) utilities for hybrid retrieval.

Rule R-54: pure Python, no framework dependencies. No Neo4j, no MongoDB,
no Cypher. This is a deterministic ranking fusion algorithm.

Phase 7 contract: BM25 ranking + vector ranking → RRF-scored fused list.

RRF formula (per the original paper, as adopted by many RAG systems):
    fused_score = sum( 1 / (k + rank_i) )
where rank_i is the 1-based position of the item in ranking i,
and k is a free parameter (default 60 per Blueprint 8.2 / constants.py).

The fused score is not a "probability" — it is a ranking heuristic.
Items are sorted by descending fused_score.
"""

from __future__ import annotations

from typing import Any

RRF_K: int = 60  # matches constants.py RRF_K; shared convention


def fuse_rrf(
    bm25_results: list[dict[str, Any]],
    vector_results: list[dict[str, Any]],
    *,
    k: int = RRF_K,
) -> list[dict[str, Any]]:
    """Fuse BM25 and vector result lists via Reciprocal Rank Fusion.

    Both inputs are lists of dicts expected to carry at minimum an
    "id" field that uniquely identifies the entity being ranked.

    For each unique id that appears in *either* list, we compute:
        fused_score = sum( 1 / (k + rank) )
    where rank is the 1-based position in that list (or +inf if absent,
    contributing 0 to the sum — so an id present only in one list still
    gets a fused score from that single list).

    Returns the merged list sorted by descending fused_score, each dict
    augmented with a "fused_score" field.
    """
    # Build rank maps: id → 1-based position
    bm25_ranks: dict[str, int] = {}
    for i, item in enumerate(bm25_results, start=1):
        item_id = _item_id(item)
        if item_id not in bm25_ranks:
            bm25_ranks[item_id] = i

    vector_ranks: dict[str, int] = {}
    for i, item in enumerate(vector_results, start=1):
        item_id = _item_id(item)
        if item_id not in vector_ranks:
            vector_ranks[item_id] = i

    # Collect all unique ids
    all_ids = set(bm25_ranks.keys()) | set(vector_ranks.keys())

    # Compute fused scores
    fused: list[tuple[float, dict[str, Any]]] = []
    for item_id in all_ids:
        bm25_rank = bm25_ranks.get(item_id, float("inf"))
        vector_rank = vector_ranks.get(item_id, float("inf"))

        # 1/(k + rank) contributes 0 when rank is inf (item absent)
        bm25_contrib = 1.0 / (k + bm25_rank) if bm25_rank != float("inf") else 0.0
        vector_contrib = 1.0 / (k + vector_rank) if vector_rank != float("inf") else 0.0

        fused_score = bm25_contrib + vector_contrib

        # Pull the "best" property bag: prefer the BM25 entry, fall back
        # to vector, then build a minimal merged dict
        entry = _merge_entry(bm25_results, vector_results, item_id)
        entry["fused_score"] = round(fused_score, 6)
        fused.append((fused_score, entry))

    # Sort descending by fused_score
    fused.sort(key=lambda x: x[0], reverse=True)
    return [entry for _, entry in fused]


def _item_id(item: dict[str, Any]) -> str:
    """Extract a stable string id from a result dict."""
    return str(item.get("id", item.get("name", str(hash(frozenset(item.items()))))))


def _merge_entry(
    bm25_results: list[dict[str, Any]],
    vector_results: list[dict[str, Any]],
    item_id: str,
) -> dict[str, Any]:
    """Pull the property dict for a given item id from either list."""
    for entry in bm25_results:
        if _item_id(entry) == item_id:
            return dict(entry)
    for entry in vector_results:
        if _item_id(entry) == item_id:
            return dict(entry)
    return {}


__all__ = ["fuse_rrf", "RRF_K", "_item_id", "_merge_entry"]
