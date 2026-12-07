"""Graph-derived confidence scoring for Phase 7b.

Rule R-54: pure Python, no LLM calls, no external API.
Blueprint 8.5: "Graph-derived confidence scoring — source_count,
recency, contradiction_count, verification_status".

Computes confidence = (source_score - contradiction_penalty) *
recency_factor * multiplier, using constants from app/shared/constants.py.

Clamped to [0, 1].
"""

from __future__ import annotations

from typing import Any

from app.shared.constants import (
    CONFIDENCE_CONTRADICTION_PENALTY_MAX,
    CONFIDENCE_CONTRADICTION_PENALTY_PER,
    CONFIDENCE_LOW_THRESHOLD,
    CONFIDENCE_SOURCE_BASE,
    CONFIDENCE_SOURCE_MAX,
    CONFIDENCE_SOURCE_PER_SOURCE,
    CONFIDENCE_UNVERIFIED_MULTIPLIER,
    CONFIDENCE_VERIFIED_MULTIPLIER,
    CONFIDENCE_VERY_LOW_THRESHOLD,
)

# ---------------------------------------------------------------------------
# Recency scoring (Blueprint 8.5)
# ---------------------------------------------------------------------------

# Default decay half-life for recency (days). Sources older than this
# receive a proportional penalty; fresher sources are unaffected.
_RECENCY_HALF_LIFE_DAYS = 365


def _recency_factor(recency_days: int | None) -> float:
    """Return a recency factor in (0, 1] based on days since source.

    Uses a half-life model: factor = 1.0 if recency_days is None,
    otherwise factor = 1 / (1 + recency_days / RECENCY_HALF_LIFE_DAYS).
    The factor approaches 0 as recency_days grows, never exactly 0.
    """
    if recency_days is None:
        return 1.0
    return 1.0 / (1.0 + recency_days / _RECENCY_HALF_LIFE_DAYS)


# ---------------------------------------------------------------------------
# Confidence scoring
# ---------------------------------------------------------------------------


def score_confidence(
    source_count: int = 0,
    contradiction_count: int = 0,
    verified: bool = False,
    recency_days: int | None = None,
) -> float:
    """Compute a graph-derived confidence score.

    Blueprint 8.5 formula:

        confidence = (source_score - contradiction_penalty) *
                     recency_factor * verification_multiplier

    where:

        source_score = CONFIDENCE_SOURCE_BASE +
                       source_count * CONFIDENCE_SOURCE_PER_SOURCE,
                       capped at CONFIDENCE_SOURCE_MAX.

        contradiction_penalty =
                    min(CONFIDENCE_CONTRADICTION_PENALTY_MAX,
                        contradiction_count * CONFIDENCE_CONTRADICTION_PENALTY_PER).

        recency_factor = _recency_factor(recency_days).

        verification_multiplier = (
            CONFIDENCE_VERIFIED_MULTIPLIER   # 1.15
            if verified
            else CONFIDENCE_UNVERIFIED_MULTIPLIER  # 1.0
        ).

    The final result is clamped to [0.0, 1.0].

    Parameters:
        source_count: number of distinct source nodes supporting the answer
        contradiction_count: number of contradictions detected
        verified: whether the answer has been community-verified
        recency_days: days since the most recent source (None = unknown)

    Returns a float in [0, 1].
    """
    source_score = CONFIDENCE_SOURCE_BASE + source_count * CONFIDENCE_SOURCE_PER_SOURCE
    source_score = min(source_score, CONFIDENCE_SOURCE_MAX)

    contradiction_penalty = min(
        CONFIDENCE_CONTRADICTION_PENALTY_MAX,
        contradiction_count * CONFIDENCE_CONTRADICTION_PENALTY_PER,
    )

    recency_factor = _recency_factor(recency_days)

    multiplier = (
        CONFIDENCE_VERIFIED_MULTIPLIER if verified else CONFIDENCE_UNVERIFIED_MULTIPLIER
    )

    confidence = (source_score - contradiction_penalty) * recency_factor * multiplier

    return round(max(0.0, min(1.0, confidence)), 3)


def confidence_level(score: float) -> str:
    """Return a human-readable confidence level."""
    if score >= CONFIDENCE_LOW_THRESHOLD:
        return "high"
    if score >= CONFIDENCE_VERY_LOW_THRESHOLD:
        return "medium"
    return "low"


def score_from_retrieval(
    fused_results: list[dict[str, Any]],
    contradiction_count: int = 0,
    verified: bool = False,
) -> float:
    """Derive a confidence score from retrieval results.

    Uses the number of unique sources in the fused results as a proxy
    for source_count.
    """
    # Count unique source IDs
    source_ids = set()
    for result in fused_results:
        source_id = result.get("id") or result.get("source_id")
        if source_id is not None:
            source_ids.add(source_id)

    source_count = max(1, len(source_ids)) if fused_results else 0

    return score_confidence(
        source_count=source_count,
        contradiction_count=contradiction_count,
        verified=verified,
    )


# ---------------------------------------------------------------------------
# End of file
# ---------------------------------------------------------------------------
