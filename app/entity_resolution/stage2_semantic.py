"""Stage 2 of entity resolution: fastembed ONNX semantic similarity.

DEP-2 replaced the CPU PyTorch / sentence-transformers runtime with
fastembed's ONNX Runtime implementation of the same locked weights
(`sentence-transformers/all-MiniLM-L6-v2`). The public embedder interface
(embed_many, embed_text, cosine, semantic_similarity, warmup and the
singleton's `.encode`) is unchanged for callers.

`import fastembed` still pulls in ONNX Runtime, tokenizers and the model
cache, so the import remains deferred until the first call that needs the
model. `warmup()` runs one throwaway encode so the first real call is not
slow. `EmbeddingUnavailableError` remains the honest failure mode when the
model cannot load (Rule R-07: no silent stubs).
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Sequence
from typing import Any

from app.shared.constants import (
    EMBEDDING_MODEL_NAME,
    EMBEDDING_MODEL_VERSION,
    EMBEDDING_WARMUP_TEXT,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)

# The one injected seam every test uses. Returning a plain list of floats
# keeps this module free of a numpy dependency in its public surface.
Embedder = Callable[[Sequence[str]], list[list[float]]]

_model: Any | None = None


class EmbeddingUnavailableError(RuntimeError):
    """The fastembed model cannot be loaded in this process."""


class _FastEmbedEncoder:
    """Keep the old `.encode(...)` shape over fastembed's `.embed(...)`.

    FastEmbed returns L2-normalised numpy vectors for the MiniLM model. The
    naive `.encode(str_or_list, normalize_embeddings=True)` adapter keeps
    graph/writer.py and seeds/run.py on the existing embedder interface.
    """

    def __init__(self, model: Any) -> None:
        self._model = model

    def encode(
        self, texts: str | Sequence[str], normalize_embeddings: bool = True
    ) -> Any:
        single = isinstance(texts, str)
        values = [texts] if single else list(texts)
        if not values:
            return []
        vectors = list(self._model.embed(values))
        return vectors[0] if single else vectors


def get_embedding_model() -> Any:
    """Return the process-wide fastembed TextEmbedding singleton.

    The model name comes from app.shared.constants.EMBEDDING_MODEL_NAME,
    never from a literal here (Rule R-101: changing it is a corpus
    migration, so there is exactly one place to change it).
    """

    global _model
    if _model is None:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:  # pragma: no cover - depends on install
            raise EmbeddingUnavailableError(
                "fastembed is not installed; install requirements.txt"
            ) from exc

        try:
            _model = _FastEmbedEncoder(
                TextEmbedding(
                    model_name=f"sentence-transformers/{EMBEDDING_MODEL_NAME}"
                )
            )
        except Exception as exc:  # noqa: BLE001 - any load failure is the same outcome
            raise EmbeddingUnavailableError(
                f"could not load {EMBEDDING_MODEL_NAME}: {exc}"
            ) from exc

        logger.info(
            "embedding.model_loaded",
            model=EMBEDDING_MODEL_NAME,
            runtime="fastembed",
            version=EMBEDDING_MODEL_VERSION,
        )
    return _model


def embed_many(texts: Sequence[str]) -> list[list[float]]:
    """Embed several strings in one call, L2-normalised.

    Batched because both callers are inherently batched: the adversarial
    test embeds its whole name set once, and an ingestion event embeds its
    concept names together. FastEmbed returns unit-length vectors for this
    model, so cosine similarity in `cosine()` is a plain dot product.
    """

    if not texts:
        return []
    model = get_embedding_model()
    vectors = model.encode(list(texts), normalize_embeddings=True)
    return [[float(value) for value in vector] for vector in vectors]


def embed_text(text: str) -> list[float]:
    """Embed one string."""

    return embed_many([text])[0]


async def async_embed_text(text: str) -> list[float]:
    """Async wrapper around embed_text using asyncio.to_thread."""

    return await asyncio.to_thread(embed_text, text)


async def async_embed_many(texts: Sequence[str]) -> list[list[float]]:
    """Async wrapper around embed_many using asyncio.to_thread."""

    return await asyncio.to_thread(embed_many, texts)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity in [-1, 1]; 0.0 for a zero vector.

    Inputs are expected L2-normalised, but the norms are still computed:
    a caller passing raw vectors should get the right answer rather than a
    silently wrong dot product.
    """

    if len(a) != len(b):
        raise ValueError(f"vector length mismatch: {len(a)} vs {len(b)}")
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def semantic_similarity(
    name_a: str, name_b: str, *, embedder: Embedder | None = None
) -> float:
    """Stage 2's output for one pair: cosine similarity of the two name
    embeddings, mapped from [-1, 1] to [0, 1] so it can be blended with the
    other stages' scores without a negative term cancelling real evidence.

    Raises EmbeddingUnavailableError if the model cannot load and no
    embedder was injected — the caller decides what that means, this
    function does not invent a number.
    """

    embed = embedder or embed_many
    vector_a, vector_b = embed([name_a, name_b])
    return (cosine(vector_a, vector_b) + 1.0) / 2.0


def warmup() -> float:
    """Load the model and run one throwaway encode. Returns seconds taken.

    Called from the app lifespan. Deliberately lets EmbeddingUnavailableError
    propagate: startup decides whether a missing model is fatal (it is not —
    the app still ingests and resolves lexically) and must log the truth.
    """

    started = time.perf_counter()
    embed_text(EMBEDDING_WARMUP_TEXT)
    elapsed = time.perf_counter() - started
    logger.info("embedding.model_warm", seconds=round(elapsed, 3))
    return elapsed
