"""Tests for the three contradiction types.

Neo4j is mocked at the repository boundary; the integration test in
tests/test_phase6_integration_graph.py proves the Cypher against a real
database. These tests pin the rules: what counts as a claim, which type a
conflict gets, and that a replayed event cannot create a second node.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.graph import contradiction_repository
from app.graph.contradiction_detector import (
    Claims,
    detect_contradictions,
    extract_claims,
)
from app.graph.contradiction_repository import (
    ContradictionRecord,
    SourceClaim,
    SupersededDecision,
    contradiction_key,
)
from app.shared.event_schema import SourceType, UnifiedEvent

_AT = datetime(2026, 3, 1, tzinfo=UTC)


def _event(
    content: str = "we use MongoDB", external_id: str = "slack:C1:ts1"
) -> UnifiedEvent:
    return UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id=external_id,
        event_type="message",
        content=content,
        author="Priya Sharma",
        occurred_at=_AT,
        metadata={"channel": "#databases"},
    )


def _record(created: bool = True) -> ContradictionRecord:
    return ContradictionRecord(contradiction_key="key", created=created)


class TestExtractClaims:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("we use MongoDB", "MongoDB"),
            ("We're using Kafka for events", "Kafka"),
            ("The team moved to Redis", "Redis"),
            ("we adopted JWT for auth", "JWT"),
        ],
    )
    def test_positive_choice(self, text: str, expected: str) -> None:
        assert extract_claims(text).choice == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("we no longer use MongoDB", "MongoDB"),
            ("we stopped using Kafka", "Kafka"),
            ("we moved away from Postgres", "Postgres"),
        ],
    )
    def test_negated_choice(self, text: str, expected: str) -> None:
        assert extract_claims(text).negated_choice == expected

    def test_ownership_before_verb(self) -> None:
        assert (
            extract_claims("Priya Sharma owns the auth service").owner == "Priya Sharma"
        )

    def test_ownership_after_verb(self) -> None:
        assert (
            extract_claims("auth-service is owned by Priya Sharma").owner
            == "Priya Sharma"
        )

    def test_choice_topic_is_extracted(self) -> None:
        claims = extract_claims("we use PostgreSQL for payments")
        assert claims.choice == "PostgreSQL"
        assert claims.topic == "payments"

    def test_no_claim(self) -> None:
        claims = extract_claims("The deploy took eleven minutes today.")
        assert claims == Claims()

    def test_only_the_first_choice_is_taken(self) -> None:
        # The Source has one claim slot (documented in the module docstring);
        # multi-claim extraction is a Phase 7 schema change, not a silent
        # half-implementation here.
        claims = extract_claims("we use MongoDB and we moved to Kafka")
        assert claims.choice == "MongoDB"


class TestDeterministicKey:
    def test_is_order_independent(self) -> None:
        first = contradiction_key("temporal", ["b", "a"])
        second = contradiction_key("temporal", ["a", "b"])
        assert first == second

    def test_type_is_part_of_identity(self) -> None:
        assert contradiction_key("temporal", ["a"]) != contradiction_key(
            "direct_factual", ["a"]
        )


class TestDirectFactual:
    async def test_conflicting_choice_creates_a_contradiction(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def conflicting(**kwargs: Any) -> list[SourceClaim]:
            return [
                SourceClaim(
                    external_id="github:commit:abc",
                    source_type="github",
                    value="PostgreSQL",
                    asserted_at=_AT,
                )
            ]

        record = AsyncMock(return_value=_record())
        increment = AsyncMock()
        monkeypatch.setattr(
            contradiction_repository, "conflicting_choice_sources", conflicting
        )
        monkeypatch.setattr(contradiction_repository, "record_contradiction", record)
        monkeypatch.setattr(
            contradiction_repository, "increment_concept_contradiction_count", increment
        )

        findings = await detect_contradictions(
            event=_event(),
            concept_names=["databases"],
            claims=extract_claims("we use MongoDB"),
        )

        assert len(findings) == 1
        assert findings[0].contradiction_type == "direct_factual"
        assert findings[0].source_ids == ["slack:C1:ts1", "github:commit:abc"]
        assert "MongoDB" in findings[0].description
        assert "PostgreSQL" in findings[0].description
        record.assert_awaited_once()
        increment.assert_awaited_once()

    async def test_different_concept_sets_keep_one_contradiction_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A replay may name a different concept set; the key must not move."""

        async def conflicting(**kwargs: Any) -> list[SourceClaim]:
            return [
                SourceClaim(
                    external_id="github:commit:abc",
                    source_type="github",
                    value="PostgreSQL",
                    asserted_at=_AT,
                )
            ]

        record = AsyncMock(return_value=_record(created=False))
        monkeypatch.setattr(
            contradiction_repository, "conflicting_choice_sources", conflicting
        )
        monkeypatch.setattr(contradiction_repository, "record_contradiction", record)
        monkeypatch.setattr(
            contradiction_repository,
            "increment_concept_contradiction_count",
            AsyncMock(),
        )

        for concepts in (["analytics", "database"], ["analytics"]):
            await detect_contradictions(
                event=_event(),
                concept_names=concepts,
                claims=extract_claims("we use MongoDB"),
            )

        keys = {call.kwargs["key"] for call in record.await_args_list}
        assert len(keys) == 1

    async def test_detection_is_idempotent_when_the_node_exists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def conflicting(**kwargs: Any) -> list[SourceClaim]:
            return [
                SourceClaim(
                    external_id="github:commit:abc",
                    source_type="github",
                    value="PostgreSQL",
                    asserted_at=_AT,
                )
            ]

        increment = AsyncMock()
        monkeypatch.setattr(
            contradiction_repository, "conflicting_choice_sources", conflicting
        )
        monkeypatch.setattr(
            contradiction_repository,
            "record_contradiction",
            AsyncMock(return_value=_record(created=False)),
        )
        monkeypatch.setattr(
            contradiction_repository, "increment_concept_contradiction_count", increment
        )

        findings = await detect_contradictions(
            event=_event(),
            concept_names=["databases"],
            claims=extract_claims("we use MongoDB"),
        )

        assert findings[0].created is False
        # The confidence penalty must not grow just because an event was
        # redelivered or re-detected.
        increment.assert_not_awaited()


class TestTemporal:
    async def test_claim_about_a_retired_value_is_temporal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def no_conflict(**kwargs: Any) -> list[SourceClaim]:
            return []

        async def retired(**kwargs: Any) -> list[SupersededDecision]:
            return [
                SupersededDecision(
                    decision_id="decision-old",
                    statement="we decided to use MongoDB for the analytics module",
                    valid_until=datetime(2026, 1, 1, tzinfo=UTC),
                )
            ]

        monkeypatch.setattr(
            contradiction_repository, "conflicting_choice_sources", no_conflict
        )
        monkeypatch.setattr(
            contradiction_repository, "retired_decisions_for_concept", retired
        )
        monkeypatch.setattr(
            contradiction_repository,
            "record_contradiction",
            AsyncMock(return_value=_record()),
        )
        monkeypatch.setattr(
            contradiction_repository,
            "increment_concept_contradiction_count",
            AsyncMock(),
        )

        findings = await detect_contradictions(
            event=_event("we still use MongoDB"),
            concept_names=["databases"],
            claims=Claims(choice="MongoDB"),
        )

        assert len(findings) == 1
        assert findings[0].contradiction_type == "temporal"
        assert "retired" in findings[0].description

    async def test_claim_about_a_different_value_is_not_temporal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def no_conflict(**kwargs: Any) -> list[SourceClaim]:
            return []

        async def retired(**kwargs: Any) -> list[SupersededDecision]:
            return [
                SupersededDecision(
                    decision_id="decision-old",
                    statement="we decided to use MongoDB",
                    valid_until=datetime(2026, 1, 1, tzinfo=UTC),
                )
            ]

        monkeypatch.setattr(
            contradiction_repository, "conflicting_choice_sources", no_conflict
        )
        monkeypatch.setattr(
            contradiction_repository, "retired_decisions_for_concept", retired
        )
        record = AsyncMock()
        monkeypatch.setattr(contradiction_repository, "record_contradiction", record)

        findings = await detect_contradictions(
            event=_event("we use PostgreSQL now"),
            concept_names=["databases"],
            claims=Claims(choice="PostgreSQL"),
        )

        assert findings == []
        record.assert_not_awaited()


class TestCrossSourceOwnership:
    async def test_different_owner_from_another_source_type(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def owners(**kwargs: Any) -> list[SourceClaim]:
            assert kwargs["source_type"] == "slack"
            return [
                SourceClaim(
                    external_id="github:CODEOWNERS:1",
                    source_type="github",
                    value="Payments Team",
                    asserted_at=_AT,
                )
            ]

        monkeypatch.setattr(
            contradiction_repository, "conflicting_owner_sources", owners
        )
        monkeypatch.setattr(
            contradiction_repository,
            "record_contradiction",
            AsyncMock(return_value=_record()),
        )
        monkeypatch.setattr(
            contradiction_repository,
            "increment_concept_contradiction_count",
            AsyncMock(),
        )

        findings = await detect_contradictions(
            event=_event("Priya Sharma owns the auth service"),
            concept_names=["auth-service"],
            claims=Claims(owner="Priya Sharma"),
        )

        assert len(findings) == 1
        assert findings[0].contradiction_type == "cross_source_ownership"
        assert findings[0].concept_names == ["auth-service"]

    async def test_no_ownership_claim_means_no_query(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        owners = AsyncMock(return_value=[])
        monkeypatch.setattr(
            contradiction_repository, "conflicting_owner_sources", owners
        )
        monkeypatch.setattr(
            contradiction_repository,
            "conflicting_choice_sources",
            AsyncMock(return_value=[]),
        )
        monkeypatch.setattr(
            contradiction_repository,
            "retired_decisions_for_concept",
            AsyncMock(return_value=[]),
        )

        findings = await detect_contradictions(
            event=_event(), concept_names=["auth-service"], claims=Claims(choice="JWT")
        )

        assert findings == []
        owners.assert_not_awaited()
