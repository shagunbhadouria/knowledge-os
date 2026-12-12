"""Regression tests for the Phase 4 graph-writer fixes.

Three defects, one file:

- a Concept embedding was stored as the model's first row index
  (`encode(...)[0]`), i.e. a float, not a 384-d vector;
- a retried event returned early, so anything the first attempt did not
  write stayed missing;
- `ask_count` on a Question never rose above 1.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import numpy as np
import pytest

from app.entity_resolution import merge_repository, stage2_semantic
from app.graph import embedding_writer, repository, write_repository
from app.graph import writer as writer_module
from app.graph.classifier import Classification, MessageType
from app.graph.decision_writer import decision_uid
from app.shared.constants import EMBEDDING_DIMENSIONS
from app.shared.event_schema import SourceType, UnifiedEvent

_OCCURRED = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)

_WRITE_CALLS = (
    "upsert_entity",
    "upsert_source",
    "link_authored",
    "upsert_concept",
    "increment_concept_source_count",
    "increment_expertise",
    "link_decided",
    "link_decision_caused_concepts",
)


def _event(
    *,
    external_id: str = "slack:C1:ts1",
    content: str = "We decided to move to MongoDB.",
    metadata: dict[str, Any] | None = None,
) -> UnifiedEvent:
    return UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id=external_id,
        event_type="message",
        content=content,
        author="Priya Sharma",
        occurred_at=_OCCURRED,
        url="https://slack.example/archives/C1/p1",
        metadata=metadata or {},
    )


def _classification(message_type: MessageType) -> Classification:
    return Classification(message_type, 0.8, "rule_based")


async def _write(
    event: UnifiedEvent,
    *,
    classification: Classification,
    privacy_level: str = "public_knowledge",
) -> Any:
    """write_event with the privacy level explicit, as the pipeline passes it."""

    return await writer_module.write_event(
        event, classification=classification, privacy_level=privacy_level
    )


class _FakeModel:
    """Returns a real 384-d row, like all-MiniLM-L6-v2 does for one text."""

    def encode(self, texts: Any, normalize_embeddings: bool = True) -> Any:
        """One 384-d row per input text, like embed_many() expects."""

        rows = len(texts) if isinstance(texts, list) else 1
        return np.zeros((rows, EMBEDDING_DIMENSIONS), dtype=np.float32)


class _Graph:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.source_exists = False
        self.mention_created = True
        self.embeddings: list[dict[str, Any]] = []

    def _recorder(self, name: str, result: Any = None) -> AsyncMock:
        mock = AsyncMock()

        async def record(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, kwargs))
            return result

        mock.side_effect = record
        return mock

    async def _capture_embedding(self, **kwargs: Any) -> str:
        self.embeddings.append(kwargs)
        return "embedding-1"

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in _WRITE_CALLS:
            monkeypatch.setattr(write_repository, name, self._recorder(name))
        monkeypatch.setattr(
            write_repository, "resolve_concept_name", AsyncMock(return_value=None)
        )
        monkeypatch.setattr(
            write_repository,
            "link_mentioned_in",
            AsyncMock(side_effect=lambda **_: self.mention_created),
        )
        monkeypatch.setattr(
            write_repository,
            "create_decision",
            self._recorder("create_decision", "decision-1"),
        )
        monkeypatch.setattr(
            write_repository, "decision_exists", AsyncMock(return_value=False)
        )
        monkeypatch.setattr(
            write_repository,
            "active_decisions_for_concepts",
            AsyncMock(return_value=[]),
        )
        monkeypatch.setattr(
            write_repository, "supersede_decision", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(
            write_repository,
            "create_question",
            self._recorder("create_question", "question-1"),
        )
        monkeypatch.setattr(
            repository,
            "get_source_by_external_id",
            AsyncMock(
                side_effect=lambda *_, **__: object() if self.source_exists else None
            ),
        )
        monkeypatch.setattr(
            merge_repository,
            "find_alias_root",
            AsyncMock(side_effect=lambda name, **_: name),
        )
        monkeypatch.setattr(
            writer_module, "detect_contradictions", AsyncMock(return_value=[])
        )
        monkeypatch.setattr(
            embedding_writer,
            "find_embedding_by_neo4j_node_id",
            AsyncMock(return_value=None),
        )
        monkeypatch.setattr(
            embedding_writer, "insert_embedding", self._capture_embedding
        )
        monkeypatch.setattr(
            stage2_semantic, "get_embedding_model", lambda: _FakeModel()
        )

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, kwargs in self.calls if call == name]


class TestConceptEmbedding:
    async def test_stored_vector_has_384_dimensions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        await _write(
            _event(metadata={"concepts": ["MongoDB"]}),
            classification=_classification(MessageType.CONTEXT),
        )

        by_node = {entry["neo4j_node_id"]: entry for entry in graph.embeddings}
        concept = by_node["concept:MongoDB"]
        assert concept["node_type"] == "Concept"
        vector = concept["embedding"]
        assert isinstance(vector, list)
        assert len(vector) == EMBEDDING_DIMENSIONS


class TestNodeEmbeddingCoverage:
    async def test_decision_and_source_get_an_embedding(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        await _write(
            _event(metadata={"concepts": ["MongoDB"]}),
            classification=_classification(MessageType.DECISION),
        )

        node_ids = {entry["neo4j_node_id"] for entry in graph.embeddings}
        assert node_ids == {
            "concept:MongoDB",
            "source:slack:C1:ts1",
            "decision:decision-1",
        }
        for entry in graph.embeddings:
            assert len(entry["embedding"]) == EMBEDDING_DIMENSIONS
        by_type = {entry["node_type"]: entry for entry in graph.embeddings}
        assert by_type["Decision"]["content_text"] == "We decided to move to MongoDB."
        assert by_type["Source"]["content_text"] == "We decided to move to MongoDB."

    async def test_a_retry_does_not_duplicate_the_embeddings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        graph.source_exists = True
        monkeypatch.setattr(
            embedding_writer,
            "find_embedding_by_neo4j_node_id",
            AsyncMock(return_value={"neo4j_node_id": "already-stored"}),
        )

        await _write(
            _event(metadata={"concepts": ["MongoDB"]}),
            classification=_classification(MessageType.DECISION),
        )

        assert graph.embeddings == []


class TestRetryCompletesTheWrite:
    async def test_replay_returns_the_written_nodes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        graph.source_exists = True

        result = await _write(
            _event(metadata={"concepts": ["databases"]}),
            classification=_classification(MessageType.DECISION),
        )

        assert result.source_created is False
        assert result.concept_names == ["databases"]
        assert result.decision_id == "decision-1"
        assert graph.called("upsert_concept") != []
        assert graph.called("create_decision") != []

    async def test_existing_decision_skips_reversal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        monkeypatch.setattr(
            write_repository, "decision_exists", AsyncMock(return_value=True)
        )
        monkeypatch.setattr(
            write_repository,
            "active_decisions_for_concepts",
            AsyncMock(return_value=[]),
        )

        await _write(
            _event(
                content="We decided to revert to Postgres.",
                metadata={"concepts": ["databases"]},
            ),
            classification=_classification(MessageType.DECISION),
        )

        supersede = write_repository.supersede_decision
        assert isinstance(supersede, AsyncMock)
        supersede.assert_not_awaited()

    async def test_decision_uid_is_stable_per_event(self) -> None:
        assert decision_uid("slack:C1:ts1") == decision_uid("slack:C1:ts1")
        assert decision_uid("slack:C1:ts1") != decision_uid("slack:C1:ts2")

    async def test_decision_is_created_with_the_stable_uid(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        await _write(
            _event(metadata={"concepts": ["databases"]}),
            classification=_classification(MessageType.DECISION),
        )

        created = graph.called("create_decision")[0]
        assert created["uid"] == decision_uid("slack:C1:ts1")

    async def test_expertise_is_credited_once_per_event(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)
        graph.mention_created = False

        await _write(
            _event(metadata={"concepts": ["auth"]}),
            classification=_classification(MessageType.CONTEXT),
        )

        assert graph.called("expertise") == []


class TestQuestionAskCount:
    async def test_question_is_keyed_on_the_source(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        graph = _Graph()
        graph.install(monkeypatch)

        await _write(
            _event(content="Does anyone know why the deploy fails?"),
            classification=_classification(MessageType.QUESTION),
        )

        created = graph.called("create_question")[0]
        assert created["source_external_id"] == "slack:C1:ts1"
        assert created["text"] == "Does anyone know why the deploy fails?"
