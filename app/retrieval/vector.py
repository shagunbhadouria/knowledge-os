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
from app.retrieval.results import make_item
from app.shared.constants import EMBEDDING_DIMENSIONS, RETRIEVAL_MIN_SCORE

# ---------------------------------------------------------------------------
# Cosine helper kept for existing callers and tests
# ---------------------------------------------------------------------------


def _cosine_similarity(a: Any, b: Any) -> float:
    """Cosine similarity between two vectors (any sequence of numbers)."""

    return cosine(list(a), list(b))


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


async def vector_search(
    query_text: str,
    *,
    top_k: int = 50,
) -> list[dict[str, Any]]:
    """Embed the query and return the top-k stored embeddings."""

    collection = get_embeddings_collection()
    documents = await collection.find({}).to_list(length=None)
    if not documents:
        return []

    query_vector = await async_embed_text(query_text)
    scored: list[tuple[float, dict[str, Any]]] = []
    for document in documents:
        vector = document.get("embedding")
        node_id = document.get("neo4j_node_id")
        text = document.get("content_text")
        if not _usable_embedding(vector, node_id, text):
            continue
        similarity = cosine(query_vector, list(vector))  # type: ignore[arg-type]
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
                    },
                ),
            )
        )

    scored = _keep_relevant(scored)
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:top_k]]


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
