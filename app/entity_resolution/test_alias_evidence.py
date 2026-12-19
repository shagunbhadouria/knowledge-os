"""Tests for the alias step (shared evidence) and the adversarial names.

Covers A3 (alias evidence from name parts, email domain and concepts) and
the A5 role: "Sarah Johnson"/"Sarah Jenkins" must never merge, while
"priya", "Priya Sharma" and "U0PRIYA" must end as one person.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from neo4j import AsyncDriver

from app.entity_resolution import repository
from app.entity_resolution.alias_evidence import (
    email_domain_evidence,
    name_part_evidence,
)
from app.entity_resolution.resolver import (
    ResolutionDecision,
    merge_allowed,
    resolve_entity,
)
from app.entity_resolution.stage2_semantic import Embedder


def _embedder(vectors: dict[str, list[float]]) -> Embedder:
    def _embed(texts: Sequence[str]) -> list[list[float]]:
        return [vectors[text] for text in texts]

    return _embed


class TestNamePartEvidence:
    def test_given_name_matches_full_name(self) -> None:
        assert name_part_evidence("priya", "Priya Sharma") == 1.0

    def test_slack_id_alpha_part_matches_given_name(self) -> None:
        assert name_part_evidence("U0PRIYA", "Priya Sharma") == 1.0

    def test_two_handles_share_given_name_part(self) -> None:
        assert name_part_evidence("priya", "U0PRIYA") == 1.0

    def test_different_given_names_do_not_match(self) -> None:
        assert name_part_evidence("Anjali Sharma", "Priya Sharma") == 0.0

    def test_short_handle_does_not_match(self) -> None:
        assert name_part_evidence("ps2024", "Priya Sharma") == 0.0


class TestEmailDomainEvidence:
    def test_same_domain_and_shared_name_part(self) -> None:
        assert email_domain_evidence("priya.sharma@corp.com", "priya.s@corp.com") == 1.0

    def test_same_domain_different_people(self) -> None:
        assert email_domain_evidence("alice@corp.com", "bob@corp.com") == 0.0

    def test_different_domains(self) -> None:
        assert email_domain_evidence("priya@corp.com", "priya@example.org") == 0.0


class TestAliasResolution:
    async def _resolve(
        self, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> tuple[ResolutionDecision, str | None, float, float]:
        async def candidates(
            *, limit: int = 500, driver: AsyncDriver | None = None
        ) -> list[tuple[str, list[str]]]:
            return [("Priya Sharma", ["ps2024", "priya_s"])]

        async def concepts(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> list[str]:
            return ["PostgreSQL", "MongoDB"]

        monkeypatch.setattr(repository, "list_entity_candidates", candidates)
        monkeypatch.setattr(repository, "get_entity_concept_names", concepts)

        vectors = {name: [1.0, 0.0], "Priya Sharma": [1.0, 0.0]}
        result = await resolve_entity(
            name,
            event_concepts=["PostgreSQL", "MongoDB"],
            embedder=_embedder(vectors),
        )
        return (
            result.decision,
            result.matched_canonical_name,
            result.confidence,
            result.candidates[0].graph,
        )

    @pytest.mark.parametrize("name", ["priya", "Priya Sharma", "U0PRIYA"])
    async def test_three_names_end_as_one_person(
        self, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> None:
        decision, matched, confidence, graph = await self._resolve(monkeypatch, name)

        assert decision is ResolutionDecision.AUTO_MERGE
        assert matched == "Priya Sharma"
        assert confidence == pytest.approx(1.0)
        assert graph == 1.0

    async def test_sarah_jenkins_does_not_merge_into_sarah_johnson(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def candidates(
            *, limit: int = 500, driver: AsyncDriver | None = None
        ) -> list[tuple[str, list[str]]]:
            return [("Sarah Johnson", [])]

        async def concepts(
            canonical_name: str, *, driver: AsyncDriver | None = None
        ) -> list[str]:
            return ["PostgreSQL", "MongoDB"]

        monkeypatch.setattr(repository, "list_entity_candidates", candidates)
        monkeypatch.setattr(repository, "get_entity_concept_names", concepts)

        result = await resolve_entity(
            "Sarah Jenkins",
            event_concepts=["PostgreSQL", "MongoDB"],
            embedder=_embedder(
                {"Sarah Jenkins": [1.0, 0.0], "Sarah Johnson": [1.0, 0.0]}
            ),
        )

        assert result.decision is ResolutionDecision.REVIEW
        assert result.candidates[0].decision is ResolutionDecision.REVIEW
        assert result.candidates[0].confidence == pytest.approx(0.7663076923076922)
        assert merge_allowed("Sarah Jenkins", "Sarah Johnson", 1.0, alias=1.0) is False
