"""Vector search over the stored 384-d embeddings in MongoDB.

DEBT-008: MongoDB Atlas `$vectorSearch` is unavailable locally (plain
`mongo:7` has no mongot), so this module ranks the stored vectors with cosine
similarity in process. The call shape stays Atlas-compatible.

The previous version swallowed every MongoDB error with
`except Exception: stored_docs = []`, so a broken database looked like "no
matches" and the query answered with nothing. Errors propagate now.
"""

from __future__ import annotations

from typing import Any

from app.database.mongodb import get_embeddings_collection
from app.entity_resolution.stage2_semantic import async_embed_text, cosine
from app.retrieval.node_existence import drop_missing_nodes
from app.retrieval.results import make_item
from app.shared.constants import (
    ATLAS_SCORE_TO_COSINE_OFFSET,
    ATLAS_SCORE_TO_COSINE_SCALE,
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL_NAME,
    EMBEDDING_MODEL_VERSION,
    RETRIEVAL_MIN_SCORE,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# Cosine helper kept for existing callers and tests
# ---------------------------------------------------------------------------


def _cosine_similarity(a: Any, b: Any) -> float:
    """Cosine similarity between two vectors (any sequence of numbers)."""

    return cosine(list(a), list(b))


def _atlas_score_to_cosine(score: float) -> float:
    """Convert an Atlas cosine score ((1 + cosine) / 2) to raw cosine."""

    return ATLAS_SCORE_TO_COSINE_SCALE * score + ATLAS_SCORE_TO_COSINE_OFFSET


def _usable_embedding(vector: Any, node_id: Any, text: Any) -> bool:
    """True when a stored embedding row is searchable."""

    return (
        isinstance(vector, list)
        and len(vector) == EMBEDDING_DIMENSIONS
        and isinstance(node_id, str)
        and bool(node_id)
        and isinstance(text, str)
        and bool(text.strip())
    )


def _keep_relevant(
    scored: list[tuple[float, dict[str, Any]]],
) -> list[tuple[float, dict[str, Any]]]:
    """Drop vector hits far below the best similarity for this query."""
    if not scored:
        return scored
    cutoff = max(pair[0] for pair in scored) * 0.5
    return [pair for pair in scored if pair[0] >= cutoff]


# ---------------------------------------------------------------------------
# Vector search interface
# ---------------------------------------------------------------------------


_FALLBACK_ROW_CAP = 10000


def _atlas_pipeline(query_vector: list[float], top_k: int) -> list[dict[str, Any]]:
    return [
        {
            "$vectorSearch": {
                "index": "vector_index",
                "path": "embedding",
                "queryVector": query_vector,
                "numCandidates": top_k * 10,
                "limit": top_k,
                "filter": {
                    "embedding_model": EMBEDDING_MODEL_NAME,
                    "embedding_model_version": EMBEDDING_MODEL_VERSION,
                },
            }
        }
    ]


def _atlas_items(documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for document in documents:
        node_id = document.get("neo4j_node_id")
        text = document.get("content_text")
        if not isinstance(node_id, str) or not node_id:
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        results.append(
            make_item(
                node_id=node_id,
                node_type=str(document.get("node_type") or "Concept"),
                text=text,
                score=_atlas_score_to_cosine(float(document.get("score", 0.0))),
                origin="vector",
                properties={
                    "raw_event_id": document.get("raw_event_id"),
                    "embedding_model": document.get("embedding_model"),
                    "valid_from": document.get("valid_from"),
                    "valid_until": document.get("valid_until"),
                    "source_type": document.get("source_type"),
                    "unvetted": bool(document.get("unvetted", False)),
                },
            )
        )
    return results


async def _atlas_vector_search(
    collection: Any, query_vector: list[float], top_k: int
) -> list[dict[str, Any]] | None:
    """Try Atlas $vectorSearch. Return results or None on failure."""
    try:
        pipeline = _atlas_pipeline(query_vector, top_k)
        documents = await collection.aggregate(pipeline).to_list(length=top_k)
        if not documents:
            return None
        results = _atlas_items(documents)
        return results[:top_k] if results else None
    except Exception as exc:
        # Atlas is kept when available, but a failed $vectorSearch must not
        # look like "no matches": log it before falling back in process.
        logger.warning(
            "retrieval.atlas_vector_search_failed",
            error=type(exc).__name__,
            detail=str(exc),
        )
        return None


async def _fallback_vector_search(
    collection: Any, query_vector: list[float], top_k: int
) -> list[dict[str, Any]]:
    """In-memory cosine similarity with hard row cap."""
    documents = await collection.find(
        {
            "embedding_model": EMBEDDING_MODEL_NAME,
            "embedding_model_version": EMBEDDING_MODEL_VERSION,
        }
    ).to_list(length=_FALLBACK_ROW_CAP)

    if not documents:
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    for document in documents:
        vector = document.get("embedding")
        node_id = document.get("neo4j_node_id")
        text = document.get("content_text")
        if not _usable_embedding(vector, node_id, text):
            continue
        similarity = cosine(query_vector, list(vector))
        if similarity <= 0.0 or similarity < RETRIEVAL_MIN_SCORE:
            continue
        scored.append(
            (
                similarity,
                make_item(
                    node_id=str(node_id),
                    node_type=str(document.get("node_type") or "Concept"),
                    text=str(text),
                    score=similarity,
                    origin="vector",
                    properties={
                        "raw_event_id": document.get("raw_event_id"),
                        "embedding_model": document.get("embedding_model"),
                        "valid_from": document.get("valid_from"),
                        "valid_until": document.get("valid_until"),
                        "source_type": document.get("source_type"),
                        "unvetted": bool(document.get("unvetted", False)),
                    },
                ),
            )
        )

    scored = _keep_relevant(scored)
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:top_k]]


async def vector_search(
    query_text: str,
    *,
    top_k: int = 50,
) -> list[dict[str, Any]]:
    """Embed the query and return the top-k stored embeddings."""

    collection = get_embeddings_collection()
    query_vector = await async_embed_text(query_text)

    atlas_results = await _atlas_vector_search(collection, query_vector, top_k)
    if atlas_results:
        # Scores are converted to raw cosine, so the same relevance floor
        # applies to Atlas and in-process results.
        atlas_results = [
            item for item in atlas_results if item["score"] >= RETRIEVAL_MIN_SCORE
        ]
        if atlas_results:
            return await drop_missing_nodes(atlas_results)

    fallback_results = await _fallback_vector_search(collection, query_vector, top_k)
    return await drop_missing_nodes(fallback_results)


async def vector_search_with_fallback(
    query_text: str,
    *,
    stored_vectors: list[dict[str, Any]] | None = None,
    top_k: int = 50,
) -> list[dict[str, Any]]:
    """Rank caller-supplied vectors, for tests that inject their own corpus.

    Entries need `id` (or `neo4j_node_id`), `embedding` and `text`.
    """

    vectors = stored_vectors or []
    if not vectors:
        return []

    query_vector = await async_embed_text(query_text)
    scored: list[tuple[float, dict[str, Any]]] = []
    for entry in vectors:
        embedding = entry.get("embedding")
        if not isinstance(embedding, list) or len(embedding) != EMBEDDING_DIMENSIONS:
            continue
        node_id = entry.get("id") or entry.get("neo4j_node_id")
        text = entry.get("text", "")
        similarity = cosine(query_vector, list(embedding))
        if similarity <= 0.0 or similarity < RETRIEVAL_MIN_SCORE:
            continue
        scored.append(
            (
                similarity,
                make_item(
                    node_id=str(node_id),
                    node_type=str(entry.get("node_type") or "Concept"),
                    text=str(text),
                    score=similarity,
                    origin="vector",
                    properties={
                        "similarity": round(similarity, 6),
                        "valid_from": entry.get("valid_from"),
                        "valid_until": entry.get("valid_until"),
                        "source_type": entry.get("source_type"),
                        "unvetted": bool(entry.get("unvetted", False)),
                    },
                ),
            )
        )

    scored = _keep_relevant(scored)
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:top_k]]


__all__ = [
    "vector_search",
    "vector_search_with_fallback",
    "_cosine_similarity",
]
