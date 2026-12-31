"""Unvetted marker persistence and propagation (privacy audit)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

from bson import ObjectId
from neo4j import AsyncDriver

from app.database import mongo_repository
from app.entity_resolution import merge_repository as merge_repo_module
from app.graph import repository as graph_repository
from app.graph import write_repository
from app.graph import writer as graph_writer
from app.graph.classifier import Classification, MessageType
from app.graph.writer import GraphWriteResult
from app.ingestion import pipeline
from app.ingestion.testing_support import FakeRawEventsCollection
from app.shared.event_schema import PrivacyLevel, SourceType, UnifiedEvent


def _seed(fake: FakeRawEventsCollection) -> str:
    object_id = ObjectId()
    fake.docs.append(
        {
            "_id": object_id,
            "external_id": f"ext-{object_id}",
            "processing_status": "pending",
            "privacy_level": "internal_knowledge",
            "error_message": None,
            "normalized_event": {
                "source_type": "slack",
                "external_id": f"ext-{object_id}",
                "event_type": "message",
                "content": "A private fact in prose.",
                "author": "Priya Sharma",
                "occurred_at": datetime(2026, 3, 1, tzinfo=UTC).isoformat(),
                "url": None,
                "parent_external_id": None,
                "metadata": {},
            },
        }
    )
    return str(object_id)


async def _run(
    monkeypatch: Any, fake: FakeRawEventsCollection, *, ollama_up: bool
) -> tuple[Any, AsyncMock]:
    raw_id = _seed(fake)
    write = AsyncMock(
        return_value=GraphWriteResult(
            external_id="ext-1",
            source_created=True,
            entity_canonical_name="Priya Sharma",
        )
    )
    resolve = AsyncMock(return_value="Priya Sharma")
    classify = AsyncMock(
        return_value=Classification(MessageType.CONTEXT, 0.4, "rule_based")
    )

    async def _classify_privacy(text: str) -> PrivacyLevel:
        return PrivacyLevel.INTERNAL_KNOWLEDGE

    monkeypatch.setattr(pipeline, "classify_privacy", _classify_privacy)
    monkeypatch.setattr(pipeline, "ollama_available", lambda: ollama_up)
    await pipeline.process_raw_event(
        raw_id, classify=classify, resolve_author=resolve, write=write
    )
    return fake.docs[0], write


async def test_raw_event_is_marked_unvetted_when_ollama_is_down(
    _raw_events: FakeRawEventsCollection, monkeypatch: Any
) -> None:
    doc, write = await _run(monkeypatch, _raw_events, ollama_up=False)

    assert doc["unvetted"] is True
    assert write.await_args is not None
    assert write.await_args.kwargs["unvetted"] is True


async def test_raw_event_is_vetted_when_ollama_answered(
    _raw_events: FakeRawEventsCollection, monkeypatch: Any
) -> None:
    doc, write = await _run(monkeypatch, _raw_events, ollama_up=True)

    assert doc["unvetted"] is False
    assert write.await_args is not None
    assert write.await_args.kwargs["unvetted"] is False


class _Session:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def run(self, cypher: str, **params: Any) -> MagicMock:
        self.calls.append((cypher, params))
        result = MagicMock()
        result.single = AsyncMock(return_value=None)
        return result


class _Driver:
    def __init__(self) -> None:
        self.session_obj = _Session()

    def session(self) -> _Session:
        return self.session_obj


async def test_source_and_concept_writes_store_unvetted_marker() -> None:
    driver = _Driver()
    now = datetime(2026, 3, 1, tzinfo=UTC)
    await write_repository.upsert_source(
        external_id="ext-1",
        source_type=SourceType.SLACK,
        url=None,
        author_id="Priya Sharma",
        content_preview="text",
        ingested_at=now,
        privacy_level="internal_knowledge",
        unvetted=True,
        driver=cast(AsyncDriver, driver),
    )
    await write_repository.upsert_concept(
        "CSS", now=now, unvetted=True, driver=cast(AsyncDriver, driver)
    )

    cypher_source, params_source = driver.session_obj.calls[0]
    assert "unvetted" in cypher_source
    assert params_source["unvetted"] is True
    cypher_concept, params_concept = driver.session_obj.calls[1]
    assert "unvetted" in cypher_concept
    assert params_concept["unvetted"] is True


async def test_embedding_row_stores_unvetted_marker(
    monkeypatch: Any,
) -> None:
    inserted: list[dict[str, Any]] = []

    class _Collection:
        async def insert_one(self, doc: dict[str, Any]) -> Any:
            inserted.append(doc)
            return MagicMock(inserted_id="id")

    monkeypatch.setattr(
        mongo_repository, "get_embeddings_collection", lambda: _Collection()
    )
    await mongo_repository.insert_embedding(
        raw_event_id="file:abc:1",
        neo4j_node_id="source:file:abc:1",
        node_type="Source",
        content_text="text",
        embedding=[0.0] * 384,
        unvetted=True,
    )

    assert inserted[0]["unvetted"] is True


async def test_write_event_forwards_unvetted_flag(monkeypatch: Any) -> None:
    captured: list[dict[str, Any]] = []

    async def fake_core(*args: Any, **kwargs: Any) -> Any:
        captured.append(kwargs)
        return ([], None, [], None, MagicMock(topic=None))

    monkeypatch.setattr(graph_writer, "_write_core", fake_core)
    monkeypatch.setattr(
        graph_repository,
        "get_source_by_external_id",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        merge_repo_module, "find_alias_root", AsyncMock(return_value="Priya")
    )
    monkeypatch.setattr(
        graph_writer, "detect_contradictions", AsyncMock(return_value=[])
    )

    event = UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id="ext-1",
        event_type="message",
        content="text",
        author="Priya Sharma",
        occurred_at=datetime(2026, 3, 1, tzinfo=UTC),
    )
    await graph_writer.write_event(
        event,
        classification=Classification(MessageType.CONTEXT, 0.4, "rule_based"),
        unvetted=True,
    )

    assert captured and captured[0]["unvetted"] is True
