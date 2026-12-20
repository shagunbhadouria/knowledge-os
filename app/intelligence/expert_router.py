"""Contribution-weighted expert routing.

Blueprint 8.2 / Phase 9: find experts for a concept and assess gap risk.
"""

from __future__ import annotations

from typing import Any

from app.shared.constants import (
    EXPERTISE_SCORE_MAX,
    GAP_RISK_HIGH,
    GAP_RISK_LOW,
    GAP_RISK_MEDIUM,
)
from app.shared.logger import get_logger
from app.shared.schemas import Expert

logger = get_logger(__name__)


def clamp_contribution_score(score: float) -> float:
    """Keep a contribution score on the 0-100 scale."""

    return min(max(score, 0.0), EXPERTISE_SCORE_MAX)


def gap_risk_for_experts(experts: list[Expert]) -> str:
    """Gap risk for a concept's expert list.

    - no expert at all: high, nobody can answer the question
    - one expert: high, a single point of failure
    - two experts: medium, shared risk
    - 3+ experts but the top contributor has under half the weight: high,
      knowledge is spread thin
    - otherwise: low
    """
    if not experts:
        return GAP_RISK_HIGH
    total_score = sum(e.contribution_score for e in experts)
    top_share = experts[0].contribution_score / total_score if total_score > 0 else 1.0
    if len(experts) == 1:
        return GAP_RISK_HIGH
    if len(experts) == 2:
        return GAP_RISK_MEDIUM
    if top_share < 0.5:
        return GAP_RISK_HIGH
    return GAP_RISK_LOW


async def find_experts(concept: str) -> list[dict[str, Any]] | None:
    """Find experts for a concept via the repository layer.

    Returns None if the concept does not exist.
    """
    from app.graph import repository

    rows = await repository.list_experts_for_concept(concept)
    return rows
