"""Graph-derived confidence scoring for Phase 7b.

Rule R-54: pure Python, no LLM calls, no external API.
Blueprint 8.5: "Graph-derived confidence scoring — source_count,
recency, contradiction_count, verification_status".

Computes confidence = source_count_score * recency_score *
(1 - contradiction_penalty) * verification_multiplier, using constants
from app/shared/constants.py (Blueprint 8.5).

Clamped to [0, 1].
"""

from __future__ import annotations

from typing import Any

from app.shared.constants import (
    CONFIDENCE_CONTRADICTION_PENALTY_MAX,
    CONFIDENCE_CONTRADICTION_PENALTY_PER,
    CONFIDENCE_LOW_THRESHOLD,
    CONFIDENCE_RECENCY_FRESH,
    CONFIDENCE_RECENCY_FRESH_DAYS,
    CONFIDENCE_RECENCY_OLDER,
    CONFIDENCE_RECENCY_RECENT,
    CONFIDENCE_RECENCY_RECENT_DAYS,
    CONFIDENCE_RECENCY_STALE,
    CONFIDENCE_RECENCY_YEAR_DAYS,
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


def _recency_factor(recency_days: int | None) -> float:
    """Blueprint 8.5 bucket: <30d 1.0, <90d 0.85, <1y 0.70, older 0.50."""

    if recency_days is None:
        return CONFIDENCE_RECENCY_FRESH
    if recency_days < CONFIDENCE_RECENCY_FRESH_DAYS:
        return CONFIDENCE_RECENCY_FRESH
    if recency_days < CONFIDENCE_RECENCY_RECENT_DAYS:
        return CONFIDENCE_RECENCY_RECENT
    if recency_days < CONFIDENCE_RECENCY_YEAR_DAYS:
        return CONFIDENCE_RECENCY_OLDER
    return CONFIDENCE_RECENCY_STALE


# ---------------------------------------------------------------------------
# Confidence scoring
# ---------------------------------------------------------------------------


def _source_score(source_count: int) -> float:
    score = CONFIDENCE_SOURCE_BASE + source_count * CONFIDENCE_SOURCE_PER_SOURCE
    return min(score, CONFIDENCE_SOURCE_MAX)


def _contradiction_penalty(contradiction_count: int) -> float:
    return min(
        CONFIDENCE_CONTRADICTION_PENALTY_MAX,
        contradiction_count * CONFIDENCE_CONTRADICTION_PENALTY_PER,
    )


def _verification_multiplier(verified: bool) -> float:
    return (
        CONFIDENCE_VERIFIED_MULTIPLIER if verified else CONFIDENCE_UNVERIFIED_MULTIPLIER
    )


def score_confidence(
    source_count: int = 0,
    contradiction_count: int = 0,
    verified: bool = False,
    recency_days: int | None = None,
) -> float:
    """Blueprint 8.5 graph-derived confidence, clamped to [0, 1]."""

    confidence = (
        _source_score(source_count)
        * _recency_factor(recency_days)
        * (1.0 - _contradiction_penalty(contradiction_count))
        * _verification_multiplier(verified)
    )
    return round(max(0.0, min(1.0, confidence)), 3)


def confidence_level(score: float) -> str:
    """Return a human-readable confidence level."""
    if score >= CONFIDENCE_LOW_THRESHOLD:
        return "high"
    if score >= CONFIDENCE_VERY_LOW_THRESHOLD:
        return "medium"
    return "low"


def build_breakdown(
    *,
    source_count: int,
    contradiction_count: int = 0,
    verified: bool = False,
    recency_days: int | None = None,
) -> dict[str, float | int]:
    """Blueprint 8.5 ConfidenceScorer breakdown, as its own dict.

    Keys are exactly the four Blueprint 2.4/8.5 names:
    source_count, recency_score, contradiction_penalty,
    verification_bonus. Backs GET /graph/node/{id}'s
    confidence_breakdown field, which used to be an empty dict.
    """

    recency_score = (
        0.0 if source_count <= 0 else round(_recency_factor(recency_days), 3)
    )
    return {
        "source_count": source_count,
        "recency_score": recency_score,
        "contradiction_penalty": round(
            min(
                CONFIDENCE_CONTRADICTION_PENALTY_MAX,
                contradiction_count * CONFIDENCE_CONTRADICTION_PENALTY_PER,
            ),
            3,
        ),
        "verification_bonus": round(CONFIDENCE_VERIFIED_MULTIPLIER - 1.0, 3)
        if verified
        else 0.0,
    }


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
