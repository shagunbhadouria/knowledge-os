"""Gap-risk levels for GET /experts/{concept} (Phase 9).

The route docstring defines the rule: medium below 3 experts, high when
3+ experts split the weight and the top contributor holds under half,
else low. Two experts must therefore be "medium", not "high".
"""

from __future__ import annotations

from app.intelligence.expert_router import gap_risk_for_experts
from app.shared.constants import GAP_RISK_HIGH, GAP_RISK_LOW, GAP_RISK_MEDIUM
from app.shared.schemas import Expert


def _expert(name: str, score: float) -> Expert:
    return Expert(entity_id=name, name=name, contribution_score=score)


def test_two_experts_is_medium() -> None:
    experts = [_expert("priya", 0.9), _expert("arjun", 0.6)]
    assert gap_risk_for_experts(experts) == GAP_RISK_MEDIUM


def test_single_expert_is_medium() -> None:
    assert gap_risk_for_experts([_expert("priya", 0.9)]) == GAP_RISK_MEDIUM


def test_no_experts_is_high() -> None:
    assert gap_risk_for_experts([]) == GAP_RISK_HIGH


def test_three_experts_with_a_dominant_contributor_is_low() -> None:
    experts = [_expert("priya", 0.9), _expert("arjun", 0.4), _expert("sam", 0.3)]
    assert gap_risk_for_experts(experts) == GAP_RISK_LOW


def test_three_experts_with_spread_weight_is_high() -> None:
    experts = [_expert("priya", 0.5), _expert("arjun", 0.5), _expert("sam", 0.5)]
    assert gap_risk_for_experts(experts) == GAP_RISK_HIGH
