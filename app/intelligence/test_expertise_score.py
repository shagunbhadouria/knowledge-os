"""Contribution scores use one clear 0-100 scale (Group B1)."""

from __future__ import annotations

from app.database.seeds.run import _EXPERTISE_IN_EDGES
from app.intelligence.expert_router import clamp_contribution_score
from app.shared.constants import EXPERTISE_SCORE_MAX


def test_score_max_is_one_hundred() -> None:
    assert EXPERTISE_SCORE_MAX == 100.0


def test_clamp_keeps_scores_inside_zero_to_one_hundred() -> None:
    assert clamp_contribution_score(120.0) == 100.0
    assert clamp_contribution_score(-4.0) == 0.0
    assert clamp_contribution_score(37.5) == 37.5


def test_seeded_scores_use_the_zero_to_one_hundred_scale() -> None:
    scores = {
        (entity, concept): score for entity, concept, score, _, _ in _EXPERTISE_IN_EDGES
    }
    assert scores == {
        ("Priya Sharma", "PostgreSQL"): 90.0,
        ("Priya Sharma", "MongoDB"): 70.0,
        ("Priya Sharma", "Google OAuth"): 60.0,
        ("Arjun Mehta", "JWT auth"): 80.0,
        ("Arjun Mehta", "deployment pipeline"): 70.0,
        ("Sam Wilson", "JWT auth"): 50.0,
        ("Divya Rao", "Google OAuth"): 40.0,
    }
