"""Stage 2 of entity resolution: sentence-transformers semantic similarity.

Blueprint 2.2 / 8.1: `all-MiniLM-L6-v2`, 384 dimensions, L2-normalised,
loaded once as an in-process singleton — zero API cost, zero network
latency after load.

That sentence hides the two operational problems this module actually
exists to solve:

1. **Import cost.** `import sentence_transformers` pulls in torch and
   transformers: measured at ~130s cold on the development machine the
   first time, seconds once the OS page cache is warm. Importing it at
   module scope would therefore add that cost to *every* test run and to
   every CLI invocation that transitively imports the resolver. The import
   is deferred until the first call that genuinely needs the model.

2. **First-call cost.** Blueprint Phase 6's exit criterion is "first
   embedding call under 200ms". A bare `model.encode()` on the first call
   initialises the tokenizer and the inference graph and is much slower
   than that; `warmup()` runs one throwaway encode so the first *real*
   call is already warm. app/main.py calls warmup() on startup.

`EmbeddingUnavailableError` is the honest failure mode when the model
cannot load (deps missing, model not downloadable). The resolver treats it
as "stage 2 has no opinion this run" and logs it — it does not silently
pretend a similarity of 0 was measured (Rule R-07: no silent stubs).
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Sequence
from typing import Any

from app.shared.constants import EMBEDDING_MODEL_NAME, EMBEDDING_WARMUP_TEXT
from app.shared.logger import get_logger

logger = get_logger(__name__)

# The one injected seam every test uses. Returning a plain list of floats
# keeps this module free of a numpy dependency in its public surface.
Embedder = Callable[[Sequence[str]], list[list[float]]]

_model: Any | None = None


class EmbeddingUnavailableError(RuntimeError):
    """The sentence-transformers model cannot be loaded in this process."""


def get_embedding_model() -> Any:
    """Return the process-wide SentenceTransformer singleton.

    The model name comes from app.shared.constants.EMBEDDING_MODEL_NAME,
    never from a literal here (Rule R-101: changing it is a corpus
    migration, so there is exactly one place to change it).
    """

    global _model
    if _model is None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - depends on install
            raise EmbeddingUnavailableError(
                "sentence-transformers is not installed; install requirements.txt"
            ) from exc

        try:
            _model = SentenceTransformer(
                f"sentence-transformers/{EMBEDDING_MODEL_NAME}", device="cpu"
            )
        except Exception as exc:  # noqa: BLE001 - any load failure is the same outcome
            raise EmbeddingUnavailableError(
                f"could not load {EMBEDDING_MODEL_NAME}: {exc}"
            ) from exc

        logger.info("embedding.model_loaded", model=EMBEDDING_MODEL_NAME)
    return _model


def embed_many(texts: Sequence[str]) -> list[list[float]]:
    """Embed several strings in one call, L2-normalised.

    Batched because both callers are inherently batched: the adversarial
    test embeds its whole name set once, and an ingestion event embeds its
    concept names together. `normalize_embeddings=True` is what makes the
    cosine similarity in `cosine()` a plain dot product.
    """

    if not texts:
        return []
    model = get_embedding_model()
    vectors = model.encode(list(texts), normalize_embeddings=True)
    # `float(x)` works for both numpy arrays and torch tensors, so this
    # module never imports numpy or torch directly (no phantom dependency).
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
