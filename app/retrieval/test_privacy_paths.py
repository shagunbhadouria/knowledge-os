"""Unvetted evidence must stay marked through every retrieval path."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from neo4j import AsyncDriver

from app.query import service
from app.retrieval import vector as vector_module
from app.retrieval.bm25 import bm25_search
from app.retrieval.graph_expansion import expand_from_items
from app.retrieval.rrf import fuse_rrf
from app.shared.constants import EMBEDDING_MODEL_NAME, EMBEDDING_MODEL_VERSION
from app.shared.llm_privacy import filter_to_llm


class _Cursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    async def to_list(self, length: int | None = None) -> list[dict[str, Any]]:
        return self._docs if length is None else self._docs[:length]


class _AtlasCollection:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def aggregate(self, pipeline: object) -> _Cursor:
        return _Cursor(self._docs)


class _FallbackCollection:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def aggregate(self, pipeline: object) -> _Cursor:
        raise RuntimeError("atlas unavailable")

    def find(self, query: dict[str, Any]) -> _Cursor:
        return _Cursor(self._docs)


def _embedding_doc() -> dict[str, Any]:
    return {
        "neo4j_node_id": "source:raw",
        "node_type": "Source",
        "content_text": "UNVETTED VECTOR CANARY",
        "raw_event_id": "event:raw",
        "embedding_model": EMBEDDING_MODEL_NAME,
        "embedding_model_version": EMBEDDING_MODEL_VERSION,
        "valid_from": None,
        "valid_until": None,
        "source_type": "text",
        "embedding": [1.0] + [0.0] * 383,
        "unvetted": True,
        "score": 0.99,
    }


def _vetted_item() -> dict[str, Any]:
    return {
        "id": "source:vetted",
        "node_type": "Source",
        "text": "SAFE VETTED TEXT",
        "properties": {"unvetted": False},
    }


@pytest.mark.parametrize("mode", ["atlas", "fallback"])
async def test_stored_unvetted_embedding_never_reaches_prompt(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    doc = _embedding_doc()
    collection: Any = (
        _AtlasCollection([doc]) if mode == "atlas" else _FallbackCollection([doc])
    )
    monkeypatch.setattr(vector_module, "get_embeddings_collection", lambda: collection)

    async def fake_embed(text: str) -> list[float]:
        return [1.0] + [0.0] * 383

    monkeypatch.setattr(vector_module, "async_embed_text", fake_embed)

    async def identity(
        items: list[dict[str, Any]], **kwargs: Any
    ) -> list[dict[str, Any]]:
        return items

    monkeypatch.setattr(vector_module, "drop_missing_nodes", identity)

    hits = await vector_module.vector_search("canary", top_k=5)
    assert hits and hits[0]["id"] == "source:raw"
    fused = fuse_rrf([], hits)
    fused.append(_vetted_item())

    settings = SimpleNamespace(
        nvidia_api_key="test-key",
        nvidia_model_smart="test-model",
    )
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    captured: list[str] = []

    async def fake_completion(**kwargs: Any) -> SimpleNamespace:
        captured.append(str(kwargs["messages"][0]["content"]))
        return SimpleNamespace(text="answer")

    monkeypatch.setattr("app.shared.llm_client.chat_completion", fake_completion)

    await service._llm_answer("question", fused)

    assert captured, "expected an LLM prompt for the vetted evidence"
    assert "SAFE VETTED TEXT" in captured[0]
    assert "UNVETTED VECTOR CANARY" not in captured[0]


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _BM25Session:
    async def __aenter__(self) -> _BM25Session:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, cypher: str, **kwargs: Any) -> _Rows:
        if kwargs.get("index") == "conceptSearch":
            return _Rows(
                [
                    {
                        "n": {"name": "canary", "aliases": [], "unvetted": True},
                        "relevance": 5.0,
                    }
                ]
            )
        return _Rows([])


class _BM25Driver:
    def session(self) -> _BM25Session:
        return _BM25Session()


async def test_bm25_result_keeps_unvetted_marker() -> None:
    items = await bm25_search(
        "canary", driver=cast(AsyncDriver, _BM25Driver()), top_k=5
    )

    assert len(items) == 1
    assert items[0]["properties"]["unvetted"] is True
    allowed = await filter_to_llm(items)
    assert allowed == []


class _GraphSession:
    async def __aenter__(self) -> _GraphSession:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, cypher: str, **kwargs: Any) -> _Rows:
        seed = {"name": "seed", "unvetted": False}
        neighbour = {
            "external_id": "raw1",
            "content_preview": "UNVETTED GRAPH CANARY",
            "unvetted": True,
        }
        return _Rows(
            [
                {
                    "node_labels": [["Concept"], ["Source"]],
                    "path": [seed, "RELATED_TO", neighbour],
                    "path_names": ["seed", "UNVETTED GRAPH CANARY"],
                }
            ]
        )


class _GraphDriver:
    def session(self) -> _GraphSession:
        return _GraphSession()


async def test_graph_expansion_keeps_unvetted_marker_on_node_and_path() -> None:
    items = await expand_from_items(
        [{"id": "concept:seed"}],
        driver=cast(AsyncDriver, _GraphDriver()),
        max_results=5,
    )

    by_id = {item["id"]: item for item in items}
    assert by_id["source:raw1"]["properties"]["unvetted"] is True
    rel = next(item for item in items if item["node_type"] == "Relationship")
    assert rel["properties"]["unvetted"] is True
    assert await filter_to_llm(items) == []


class _MarkerSession:
    async def __aenter__(self) -> _MarkerSession:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, cypher: str, **kwargs: Any) -> _Rows:
        return _Rows(
            [{"id": f"source:{value}", "unvetted": True} for value in kwargs["values"]]
        )


class _MarkerDriver:
    def session(self) -> _MarkerSession:
        return _MarkerSession()


async def test_boundary_checks_stored_marker_when_item_drops_it() -> None:
    stale = {
        "id": "source:raw",
        "node_type": "Source",
        "text": "UNVETTED STORED CANARY",
        "properties": {},
    }

    allowed = await filter_to_llm([stale], driver=cast(AsyncDriver, _MarkerDriver()))

    assert allowed == []


async def test_boundary_lookup_failure_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BrokenDriver:
        def session(self) -> Any:
            raise RuntimeError("neo4j unavailable")

    stale = {
        "id": "source:raw",
        "node_type": "Source",
        "text": "UNVETTED STORED CANARY",
        "properties": {},
    }

    allowed = await filter_to_llm([stale], driver=cast(AsyncDriver, _BrokenDriver()))

    assert allowed == []
