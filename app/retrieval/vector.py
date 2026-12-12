"""In-process vector search with sentence-transformers + cosine fallback.

Rule R-54: pure Python — no Neo4j Cypher, no MongoDB $vectorSearch.
This module runs entirely in-process. The "fallback" path is used when
MongoDB Atlas Vector Search is unavailable locally (DEBT-008): we compute
cosine similarity in Python against the stored 384-d embeddings.

DEBT-008: MongoDB Atlas $vectorSearch is unavailable locally.
This module provides an in-process cosine-similarity fallback behind
the same interface so callers do not need to know which backend is active.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from app.shared.constants import EMBEDDING_DIMENSIONS, EMBEDDING_MODEL_NAME

# ---------------------------------------------------------------------------
# In-process embedding — loaded once as a singleton at startup
# ---------------------------------------------------------------------------

_embed_model = None


def _get_model() -> Any:
    """Return the sentence-transformers model, loading it on first call."""
    global _embed_model
    if _embed_model is None:
        from sentence_transformers import SentenceTransformer

        _embed_model = SentenceTransformer(EMBEDDING_MODEL_NAME)
    return _embed_model


# ---------------------------------------------------------------------------
# Embedding helper
# ---------------------------------------------------------------------------


def _cosine_similarity(
    a: np.ndarray[Any, Any],
    b: np.ndarray[Any, Any],
) -> float:
    """Cosine similarity between two 384-d vectors."""
    if np.linalg.norm(a) == 0 or np.linalg.norm(b) == 0:
        return 0.0
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


# ---------------------------------------------------------------------------
# Vector search interface
# ---------------------------------------------------------------------------


async def vector_search(
    query_text: str,
    *,
    embed_model: Any | None = None,
    top_k: int = 50,
) -> list[dict[str, Any]]:
    """Embed the query and return top-k most similar stored embeddings.

    Falls back to in-process cosine similarity against all stored
    384-d vectors when Atlas $vectorSearch is unavailable (DEBT-008).

    Returns list of dicts with at minimum: "id", "embedding", "text",
    and a computed "similarity" field (0.0 = no match, 1.0 = identical).
    """
    from app.database.mongodb import get_embeddings_collection

    # Try to read stored vectors from MongoDB first (Phase 7)
    # This populates the vector index for hybrid BM25+RRF retrieval.
    # Falls back to empty list if MongoDB is unreachable (DEBT-008 waived
    # for local mongo:7 — no mongot sidecar; real vector search only
    # against Atlas in staging/prod).
    try:
        collection = get_embeddings_collection()
        cursor = collection.find()
        stored_docs = await cursor.to_list(length=None)
    except Exception:
        stored_docs = []

    if not stored_docs:
        # No stored embeddings available — return empty list
        # (caller should handle gracefully; Phase 7 will exercise
        # this path when ingestion has populated the collection)
        return []

    # In-process: scan stored vectors and rank by cosine similarity
    # against the query embedding
    import numpy as np

    query_embedding = np.array(_get_model().encode(query_text), dtype=np.float32)

    scored: list[tuple[float, dict[str, Any]]] = []
    for vec_entry in stored_docs:
        entry_embedding = np.array(
            vec_entry.get("embedding") or vec_entry.get("vector") or [],
            dtype=np.float32,
        )
        if np.linalg.norm(query_embedding) == 0 or np.linalg.norm(entry_embedding) == 0:
            sim = 0.0
        else:
            sim = float(
                np.dot(query_embedding, entry_embedding)
                / (np.linalg.norm(query_embedding) * np.linalg.norm(entry_embedding))
            )
        entry = dict(vec_entry)
        entry["similarity"] = round(sim, 6)
        scored.append((sim, entry))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:top_k]
    return [entry for _, entry in top]


async def vector_search_with_fallback(
    query_text: str,
    *,
    stored_vectors: list[dict[str, Any]] | None = None,
    top_k: int = 50,
) -> list[dict[str, Any]]:
    """Vector search with explicit stored-vectors fallback.

    Used in unit tests where we inject the vectors directly rather than
    hitting MongoDB. The stored_vectors list expects entries with at least
    "id", "embedding" (list or np.ndarray), and optionally "text"/"metadata".
    """
    import numpy as np

    vectors = stored_vectors or []

    if not vectors:
        return []

    query_embedding = np.array(_get_model().encode(query_text), dtype=np.float32)

    scored: list[tuple[float, dict[str, Any]]] = []
    for vec_entry in vectors:
        entry_embedding = (
            np.array(vec_entry["embedding"], dtype=np.float32)
            if not isinstance(vec_entry["embedding"], np.ndarray)
            else vec_entry["embedding"]
        )
        sim = _cosine_similarity(query_embedding, entry_embedding)
        entry = dict(vec_entry)
        entry["similarity"] = round(sim, 6)
        scored.append((sim, entry))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:top_k]
    return [entry for _, entry in top]


__all__ = [
    "vector_search",
    "vector_search_with_fallback",
    "_cosine_similarity",
    "EMBEDDING_MODEL_NAME",
    "EMBEDDING_DIMENSIONS",
]
