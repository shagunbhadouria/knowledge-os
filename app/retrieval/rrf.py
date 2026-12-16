"""Reciprocal Rank Fusion (RRF) for hybrid retrieval.

Rule R-54: pure Python, no framework dependencies. No Neo4j, no MongoDB,
no Cypher. This is a deterministic ranking algorithm.

RRF formula (per the original paper, as adopted by many RAG systems):
    fused_score = sum( 1 / (k + rank_i) )
where rank_i is the 1-based position of the item in ranking i,
and k is a free parameter (default 60 per Blueprint 8.2 / constants.py).

The fused score is not a probability; it is a ranking heuristic. Items are
sorted by descending fused_score.
"""

from __future__ import annotations

from typing import Any

from app.retrieval.results import item_id

RRF_K: int = 60  # matches constants.py RRF_K; shared convention

#: Field the fused entry carries the RRF score on. Kept separate from
#: `score` so the original search score is not overwritten.
FUSED_SCORE_KEY = "fused_score"


def fuse_rrf(
    bm25_results: list[dict[str, Any]],
    vector_results: list[dict[str, Any]],
    *,
    k: int = RRF_K,
) -> list[dict[str, Any]]:
    """Fuse BM25 and vector result lists via Reciprocal Rank Fusion.

    Both inputs carry a stable `id` (see app/retrieval/results.py). A result
    missing one raises RetrievalResultError instead of being identified by a
    hash of its own dict, which used to fail on list-valued properties.
    """

    bm25_ranks: dict[str, int] = {}
    for rank, item in enumerate(bm25_results, start=1):
        bm25_ranks.setdefault(item_id(item), rank)

    vector_ranks: dict[str, int] = {}
    for rank, item in enumerate(vector_results, start=1):
        vector_ranks.setdefault(item_id(item), rank)

    entries: dict[str, dict[str, Any]] = {}
    for item in [*bm25_results, *vector_results]:
        entries.setdefault(item_id(item), dict(item))

    fused: list[tuple[float, dict[str, Any]]] = []
    for identifier, entry in entries.items():
        score = 0.0
        bm25_rank = bm25_ranks.get(identifier)
        if bm25_rank is not None:
            score += 1.0 / (k + bm25_rank)
        vector_rank = vector_ranks.get(identifier)
        if vector_rank is not None:
            score += 1.0 / (k + vector_rank)
        entry[FUSED_SCORE_KEY] = round(score, 6)
        fused.append((score, entry))

    fused.sort(key=lambda pair: pair[0], reverse=True)
    return [entry for _, entry in fused]


__all__ = ["fuse_rrf", "FUSED_SCORE_KEY", "RRF_K"]
