"""Tests for the three-stage composition and the auto-merge safety gate.

The composition is the one thing the Blueprint leaves undefined (see the
module docstring and the CHANGELOG decision), so these tests pin the
arithmetic explicitly: a later change to a weight must break a test rather
than silently move the merge boundary.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from neo4j import AsyncDriver

from app.entity_resolution import repository
from app.entity_resolution.resolver import (
    DecidingStage,
    ResolutionDecision,
    band_for,
    merge_allowed,
    resolve_entity,
    score_pair,
)
from app.entity_resolution.stage2_semantic import Embedder, EmbeddingUnavailableError
from app.shared.constants import (
    ENTITY_AUTO_MERGE_THRESHOLD,
    ENTITY_RESOLUTION_GRAPH_BOOST_MAX,
    ENTITY_RESOLUTION_LEXICAL_WEIGHT,
    ENTITY_RESOLUTION_SEMANTIC_WEIGHT,
    ENTITY_REVIEW_QUEUE_LOWER_BOUND,
)


def _embedder(vectors: dict[str, list[float]]) -> Embedder:
    def _embed(texts: Sequence[str]) -> list[list[float]]:
        return [vectors.get(text, [0.0, 1.0]) for text in texts]

    return _embed


class TestBand:
    def test_at_merge_threshold_is_merge(self) -> None:
        assert band_for(ENTITY_AUTO_MERGE_THRESHOLD) is ResolutionDecision.AUTO_MERGE

    def test_just_below_merge_threshold_is_review(self) -> None:
        assert (
            band_for(ENTITY_AUTO_MERGE_THRESHOLD - 0.001) is ResolutionDecision.REVIEW
        )

    def test_at_review_boundary_is_review(self) -> None:
        assert band_for(ENTITY_REVIEW_QUEUE_LOWER_BOUND) is ResolutionDecision.REVIEW

    def test_below_review_boundary_is_new(self) -> None:
        assert (
            band_for(ENTITY_REVIEW_QUEUE_LOWER_BOUND - 0.001)
            is ResolutionDecision.NEW_ENTITY
        )


class TestMergeAllowed:
    def test_identical_normalised_names_merge_without_graph(self) -> None:
        assert merge_allowed("Priya Sharma", "priya.sharma@corp.com", 0.0) is True

    def test_surname_conflict_blocks_even_saturated_graph(self) -> None:
        assert merge_allowed("Sarah Johnson", "Sarah Jenkins", 1.0) is False

    def test_surname_conflict_blocks_for_handles_with_surnames(self) -> None:
        assert merge_allowed("Mike Chen", "Mike Cheng", 0.0) is False

    def test_handle_needs_saturated_graph(self) -> None:
        assert merge_allowed("ps2024", "Priya Sharma", 6 / 7) is False
        # Graph alone is not enough: a handle must also have name evidence,
        # otherwise two people sharing a first name could merge into it.
        assert merge_allowed("ps2024", "Priya Sharma", 1.0) is False
        assert merge_allowed("ps2024", "Priya Sharma", 1.0, alias=1.0) is True

    def test_named_pair_needs_any_graph_evidence(self) -> None:
        assert merge_allowed("Jon Smith", "John Smith", 0.0) is False
        assert merge_allowed("Jon Smith", "John Smith", 1 / 7) is True


class TestDecide:
    def test_high_confidence_without_confirmation_is_review(self) -> None:
        # Jon Smith / John Smith: name evidence is overwhelming but there is
        # no independent confirmation, so a human decides.
        score = score_pair("Jon Smith", "John Smith", semantic=0.99, graph=0.0)
        assert score.confidence >= ENTITY_AUTO_MERGE_THRESHOLD
        assert score.decision is ResolutionDecision.REVIEW

    def test_high_confidence_with_confirmation_merges(self) -> None:
        score = score_pair("Jon Smith", "John Smith", semantic=0.99, graph=1 / 7)
        assert score.decision is ResolutionDecision.AUTO_MERGE

    def test_low_confidence_never_merges_even_with_graph(self) -> None:
        score = score_pair("Bob Jones", "Alice Cooper", semantic=0.2, graph=1.0)
        assert score.decision is ResolutionDecision.NEW_ENTITY


class TestComposition:
    def test_name_blend_weights(self) -> None:
        score = score_pair("Priya Sharma", "Priya Sharma", semantic=0.5, graph=0.0)
        expected = ENTITY_RESOLUTION_LEXICAL_WEIGHT * 1.0 + (
            ENTITY_RESOLUTION_SEMANTIC_WEIGHT * 0.5
        )
        assert score.confidence == pytest.approx(expected)

    def test_graph_boost_is_bounded(self) -> None:
        # Semantic kept low so the sum stays under 1.0 and the clamp does not
        # hide part of the boost.
        with_graph = score_pair("Jon Smith", "John Smith", semantic=0.3, graph=1.0)
        without = score_pair("Jon Smith", "John Smith", semantic=0.3, graph=0.0)
        assert with_graph.confidence - without.confidence == pytest.approx(
            ENTITY_RESOLUTION_GRAPH_BOOST_MAX
        )

    def test_graph_boost_not_applied_to_token_incompatible_pair(self) -> None:
        # Sarah Johnson / Sarah Jenkins: same first name, different surname.
        with_graph = score_pair(
            "Sarah Johnson", "Sarah Jenkins", semantic=0.99, graph=1.0
        )
        without = score_pair("Sarah Johnson", "Sarah Jenkins", semantic=0.99, graph=0.0)
        assert with_graph.confidence == pytest.approx(without.confidence)
        assert with_graph.token_compatible is False

    def test_confidence_is_clamped_to_one(self) -> None:
        score = score_pair("Priya Sharma", "Priya Sharma", semantic=1.0, graph=1.0)
        assert score.confidence == 1.0

    def test_missing_semantic_redistributes_weight_to_stage1(self) -> None:
        score = score_pair("Priya Sharma", "Priya Sharma", semantic=None, graph=0.0)
        assert score.confidence == pytest.approx(1.0)
        assert score.semantic is None


class TestDecidingStage:
    def test_graph_is_credited_when_it_flips_the_decision(self) -> None:
        # Name evidence alone lands in review; one shared neighbour is what
        # makes this an auto-merge, so Stage 3 gets the credit.
        score = score_pair("Jon Smith", "John Smith", semantic=0.99, graph=1 / 7)
        assert score.decision is ResolutionDecision.AUTO_MERGE
        assert score.deciding_stage is DecidingStage.STAGE3

    def test_names_are_credited_when_graph_is_not_needed(self) -> None:
        score = score_pair("Priya Sharma", "Priya Sharma", semantic=0.9, graph=1.0)
        assert score.deciding_stage is DecidingStage.STAGE1

    def test_no_stage_credited_when_not_merged(self) -> None:
        score = score_pair("Bob Jones", "Alice Cooper", semantic=0.1, graph=0.0)
        assert score.deciding_stage is DecidingStage.NONE


class TestResolveEntity:
    async def test_new_entity_when_no_candidate_clears_stage1(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def candidates(
            *, limit: int = 500, driver: AsyncDriver | None = None
        ) -> list[tuple[str, list[str]]]:
            return [("Alice Cooper", [])]

        monkeypatch.setattr(repository, "list_entity_candidates", candidates)

        result = await resolve_entity("Zzz Qqq", embedder=_embedder({}))

        assert result.decision is ResolutionDecision.NEW_ENTITY
        assert result.matched_canonical_name is None

    async def test_merges_an_exact_name_without_graph(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def candidates(
            *, limit: int = 500, driver: AsyncDriver | None = None
        ) -> list[tuple[str, list[str]]]:
            return [("Priya Sharma", ["ps2024"])]

        async def concepts(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> list[str]:
            return ["authentication"]

        monkeypatch.setattr(repository, "list_entity_candidates", candidates)
        monkeypatch.setattr(repository, "get_entity_concept_names", concepts)

        result = await resolve_entity(
            "priya.sharma@corp.com",
            event_concepts=["authentication"],
            embedder=_embedder(
                {"priya.sharma@corp.com": [1.0, 0.0], "Priya Sharma": [1.0, 0.0]}
            ),
        )

        assert result.decision is ResolutionDecision.AUTO_MERGE
        assert result.matched_canonical_name == "Priya Sharma"

    async def test_alias_match_counts_as_a_candidate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def candidates(
            *, limit: int = 500, driver: AsyncDriver | None = None
        ) -> list[tuple[str, list[str]]]:
            return [("Priya Sharma", ["priya s."])]

        async def concepts(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> list[str]:
            return []

        monkeypatch.setattr(repository, "list_entity_candidates", candidates)
        monkeypatch.setattr(repository, "get_entity_concept_names", concepts)

        result = await resolve_entity(
            "Priya S.",
            embedder=_embedder({"Priya S.": [1.0, 0.0], "Priya Sharma": [1.0, 0.0]}),
        )

        assert result.candidates, "an alias hit must produce a scored candidate"

    async def test_stage2_unavailable_still_resolves(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def candidates(
            *, limit: int = 500, driver: AsyncDriver | None = None
        ) -> list[tuple[str, list[str]]]:
            return [("Priya Sharma", [])]

        async def concepts(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> list[str]:
            return []

        monkeypatch.setattr(repository, "list_entity_candidates", candidates)
        monkeypatch.setattr(repository, "get_entity_concept_names", concepts)

        def unavailable(texts: Sequence[str]) -> list[list[float]]:
            raise EmbeddingUnavailableError("model missing")

        result = await resolve_entity("Priya Sharma", embedder=unavailable)

        assert result.stage2_available is False
        # Stage 1 alone is 1.0 for an exact match, and the exact-name path
        # does not need confirmation, so the entity still merges.
        assert result.decision is ResolutionDecision.AUTO_MERGE

    async def test_empty_name_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="empty entity name"):
            await resolve_entity("   ")
