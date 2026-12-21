"""Tests for the graph writer.

Neo4j is mocked at the repository boundary: these tests assert the writer's
decisions (which node, which weight, which reversal, which provenance) — the
Cypher itself is exercised by the Phase 6 integration tests.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.entity_resolution import merge_repository, stage2_semantic
from app.graph import repository, write_repository
from app.graph import writer as writer_module
from app.graph.classifier import Classification, MessageType
from app.graph.contradiction_detector import ContradictionFinding
from app.graph.write_repository import DecisionRecord
from app.graph.writer import (
    decision_statement,
    extract_concepts,
    is_reversal,
    write_event,
)
from app.shared.constants import EMBEDDING_DIMENSIONS
from app.shared.event_schema import SourceType, UnifiedEvent

_OCCURRED = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _event(
    *,
    content: str = "We decided to move to MongoDB.",
    metadata: dict[str, Any] | None = None,
    author: str | None = "Priya Sharma",
) -> UnifiedEvent:
    return UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id="slack:C1:ts1",
        event_type="message",
        content=content,
        author=author,
        occurred_at=_OCCURRED,
        url="https://slack.example/archives/C1/p1",
        metadata=metadata or {},
    )


def _classification(message_type: MessageType) -> Classification:
    return Classification(message_type, 0.8, "rule_based")


class _FakeVector:
    def tolist(self) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS


class _FakeModel:
    def encode(self, text: str, normalize_embeddings: bool = True) -> _FakeVector:
        return _FakeVector()


class _Graph:
    """Records every repository call the writer makes."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.mention_created = True
        self.superseded = True
        self.active_decisions: list[DecisionRecord] = []
        self.concept_lookup: dict[str, str] = {}

    def _recorder(self, name: str, result: Any = None) -> AsyncMock:
        mock = AsyncMock()

        async def record(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, kwargs))
            return result

        mock.side_effect = record
        return mock

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        repo = write_repository
        monkeypatch.setattr(repo, "upsert_entity", self._recorder("upsert_entity"))
        monkeypatch.setattr(repo, "upsert_source", self._recorder("upsert_source"))
        monkeypatch.setattr(repo, "link_authored", self._recorder("link_authored"))
        monkeypatch.setattr(repo, "upsert_concept", self._recorder("upsert_concept"))
        monkeypatch.setattr(
            repo, "increment_concept_source_count", self._recorder("source_count")
        )
        monkeypatch.setattr(repo, "increment_expertise", self._recorder("expertise"))
        monkeypatch.setattr(
            repo,
            "resolve_concept_name",
            AsyncMock(side_effect=lambda name, **_: self.concept_lookup.get(name)),
        )
        monkeypatch.setattr(
            repo,
            "link_mentioned_in",
            AsyncMock(side_effect=lambda **kwargs: self.mention_created),
        )
        monkeypatch.setattr(repo, "decision_exists", AsyncMock(return_value=False))
        monkeypatch.setattr(
            repo, "create_decision", AsyncMock(return_value="decision-1")
        )
        monkeypatch.setattr(repo, "link_decided", self._recorder("link_decided"))
        monkeypatch.setattr(
            repo, "link_decision_caused_concepts", self._recorder("caused")
        )
        monkeypatch.setattr(
            repo, "create_question", AsyncMock(return_value="question-1")
        )
        monkeypatch.setattr(
            repo,
            "active_decisions_for_concepts",
            AsyncMock(side_effect=lambda names, **_: self.active_decisions),
        )
        monkeypatch.setattr(
            repo,
            "supersede_decision",
            AsyncMock(side_effect=lambda **_: self.superseded),
        )
        monkeypatch.setattr(
            repository,
            "get_source_by_external_id",
            AsyncMock(return_value=None),
        )
        monkeypatch.setattr(
            merge_repository,
            "find_alias_root",
            AsyncMock(side_effect=lambda name, **_: name),
        )
        monkeypatch.setattr(
            stage2_semantic, "get_embedding_model", lambda: _FakeModel()
        )

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]


class TestPureHelpers:
    async def test_explicit_concepts_are_used(self) -> None:
        event = _event(metadata={"concepts": ["auth", "JWT", "auth"]})
        assert await extract_concepts(event) == ["auth", "JWT"]

    async def test_repo_metadata_is_not_a_concept(self) -> None:
        event = _event(metadata={"repo": "payments-service"}, content="   ")
        assert await extract_concepts(event) == []

    async def test_channel_metadata_is_not_a_concept(self) -> None:
        event = _event(metadata={"channel": "#auth-service"}, content="   ")
        assert await extract_concepts(event) == []

    async def test_file_name_is_not_a_concept(self) -> None:
        event = _event(metadata={"filename": "lecture_notes_os.pdf"}, content="   ")
        assert await extract_concepts(event) == []

    @pytest.mark.parametrize(
        ("source_type", "metadata"),
        [
            (SourceType.GITHUB, {"repo": "payments-service"}),
            (SourceType.SLACK, {"channel": "#auth-service"}),
            (SourceType.FILE, {"filename": "auth-notes.md"}),
        ],
    )
    async def test_content_decides_concepts_for_every_source(
        self, source_type: SourceType, metadata: dict[str, Any]
    ) -> None:
        event = UnifiedEvent(
            source_type=source_type,
            external_id=f"{source_type.value}:1",
            event_type="message",
            content="we moved authentication to JWT",
            author="Priya Sharma",
            occurred_at=_OCCURRED,
            url="https://example.test/1",
            metadata=metadata,
        )

        assert await extract_concepts(event) == ["authentication", "JWT"]

    async def test_no_topical_metadata_yields_no_concepts(self) -> None:
        assert (
            await extract_concepts(_event(metadata={"sha": "abc"}, content="   ")) == []
        )

    async def test_rule_fallback_keeps_technology_names_not_the_verb(
        self,
    ) -> None:
        event = _event(content="we switched to jwt and redis for login")

        assert await extract_concepts(event) == ["jwt", "redis"]

    async def test_rule_fallback_returns_nothing_for_small_talk(self) -> None:
        event = _event(content="Thanks everyone, please review tomorrow")

        assert await extract_concepts(event) == []

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("We decided to revert to Postgres.", "revert"),
            ("Rolling back the MongoDB migration.", "rolling back"),
            ("We are no longer using Kafka.", "no longer using"),
            ("Use Redis Streams.", None),
        ],
    )
    def test_reversal_detection(self, text: str, expected: str | None) -> None:
        assert is_reversal(text) == expected

    def test_decision_statement_keeps_first_sentence(self) -> None:
        event = _event(
            content="We decided to use MongoDB. The reasoning was schema flexibility."
        )
        assert decision_statement(event) == "We decided to use MongoDB."

    def test_decision_statement_truncates(self) -> None:
        event = _event(content="x" * 900)
        assert len(decision_statement(event)) <= 500


class TestWriteEvent:
    async def test_replay_short_circuits_without_touching_graph(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        monkeypatch.setattr(
            repository,
            "get_source_by_external_id",
            AsyncMock(return_value=object()),
        )

        result = await write_event(
            _event(), classification=_classification(MessageType.CONTEXT)
        )

        assert result.source_created is False
        # Replay short-circuits: no graph writes that touch
        # last_active_at or mention_count.
        assert graph.called("upsert_entity") == []
        assert graph.called("link_mentioned_in") == []

    async def test_contradictions_reach_the_result(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        finding = ContradictionFinding(
            contradiction_type="direct_factual",
            description="a says X, b says Y",
            concept_names=["databases"],
            source_ids=["slack:C1:ts1", "github:commit:abc"],
        )
        monkeypatch.setattr(
            writer_module, "detect_contradictions", AsyncMock(return_value=[finding])
        )

        result = await write_event(
            _event(), classification=_classification(MessageType.CONTEXT)
        )

        assert result.contradictions == [finding]

    async def test_follows_alias_root_before_writing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        monkeypatch.setattr(
            merge_repository,
            "find_alias_root",
            AsyncMock(return_value="Priya Sharma"),
        )

        result = await write_event(
            _event(author="ps2024"), classification=_classification(MessageType.CONTEXT)
        )

        assert result.entity_canonical_name == "Priya Sharma"
        entity_calls = graph.called("upsert_entity")
        assert entity_calls[0]["canonical_name"] == "Priya Sharma"
        assert entity_calls[0]["alias"] == "ps2024"
        assert graph.called("link_authored")[0]["entity"] == "Priya Sharma"

    @pytest.mark.parametrize(
        ("message_type", "weight"),
        [
            (MessageType.DECISION, 1.0),
            (MessageType.SOLUTION, 0.8),
            (MessageType.CONTEXT, 0.4),
            (MessageType.QUESTION, 0.2),
            (MessageType.NOISE, 0.0),
        ],
    )
    async def test_expertise_weight_by_message_type(
        self,
        monkeypatch: pytest.MonkeyPatch,
        message_type: MessageType,
        weight: float,
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        await write_event(
            _event(
                content="Substantive content about the auth service.",
                metadata={"concepts": ["auth"]},
            ),
            classification=_classification(message_type),
        )

        calls = graph.called("expertise")
        assert calls, "a concept was linked, so expertise must be credited"
        assert calls[0]["delta"] == weight

    async def test_source_count_increments_only_on_new_mention(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        graph.mention_created = False

        await write_event(
            _event(metadata={"concepts": ["auth"]}),
            classification=_classification(MessageType.CONTEXT),
        )

        assert graph.called("source_count") == []

    async def test_existing_concept_is_reused_and_surface_form_becomes_alias(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        graph.concept_lookup = {"auth": "authentication"}

        result = await write_event(
            _event(metadata={"concepts": ["auth"]}),
            classification=_classification(MessageType.CONTEXT),
        )

        assert result.concept_names == ["authentication"]
        assert graph.called("upsert_concept")[0]["name"] == "authentication"
        assert graph.called("upsert_concept")[0]["alias"] == "auth"

    async def test_decision_records_provenance(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        result = await write_event(
            _event(
                content="We decided to move to MongoDB.",
                metadata={"concepts": ["databases"]},
            ),
            classification=_classification(MessageType.DECISION),
        )

        assert result.decision_id == "decision-1"
        created = graph.called("link_decided")[0]
        assert created["entity"] == "Priya Sharma"
        assert created["decided_at"] == _OCCURRED
        assert created["confidence"] == 0.8
        assert graph.called("caused")[0]["concept_names"] == ["databases"]

    async def test_reversal_supersedes_the_newest_active_decision(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        graph.active_decisions = [
            DecisionRecord(
                decision_id="old-decision",
                statement="We decided to move to MongoDB.",
                decided_at=datetime(2025, 1, 1, tzinfo=UTC),
            )
        ]

        result = await write_event(
            _event(
                content="We decided to revert to Postgres.",
                metadata={"concepts": ["databases"]},
            ),
            classification=_classification(MessageType.DECISION),
        )

        assert result.reversed_decision_ids == ["old-decision"]
        supersede = write_repository.supersede_decision
        assert isinstance(supersede, AsyncMock)
        call = supersede.await_args
        assert call is not None
        kwargs = call.kwargs
        assert kwargs["decision_id"] == "old-decision"
        assert kwargs["new_decision_id"] == "decision-1"
        assert kwargs["reversed_at"] == _OCCURRED

    async def test_non_reversal_does_not_supersede(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        graph.active_decisions = [
            DecisionRecord(
                decision_id="old-decision",
                statement="We decided to move to MongoDB.",
                decided_at=datetime(2025, 1, 1, tzinfo=UTC),
            )
        ]

        result = await write_event(
            _event(
                content="We decided to add read replicas as well.",
                metadata={"concepts": ["databases"]},
            ),
            classification=_classification(MessageType.DECISION),
        )

        assert result.reversed_decision_ids == []
        supersede = write_repository.supersede_decision
        assert isinstance(supersede, AsyncMock)
        supersede.assert_not_awaited()

    async def test_question_node_is_created(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        result = await write_event(
            _event(
                content="Does anyone know why the deploy fails?",
                metadata={"concepts": ["deploy"]},
            ),
            classification=_classification(MessageType.QUESTION),
        )

        assert result.question_id == "question-1"
        create = write_repository.create_question
        assert isinstance(create, AsyncMock)
        call = create.await_args
        assert call is not None
        assert call.kwargs["asked_by"] == "Priya Sharma"

    async def test_noise_writes_the_source_but_no_decision_or_question(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        result = await write_event(
            _event(content="lgtm", metadata={"concepts": ["auth"]}),
            classification=_classification(MessageType.NOISE),
        )

        assert result.source_created is True
        assert result.decision_id is None
        assert result.question_id is None
        # Weight 0: a reaction must not build expertise.
        assert graph.called("expertise")[0]["delta"] == 0.0
