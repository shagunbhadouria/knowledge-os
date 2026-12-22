"""Regression tests: out-of-scope queries must abstain.

The inputs below are realistic shapes from the live local stack:

- Neo4j FULLTEXT returns unrelated Source documents for question filler
  words ("what", "is", "the") when the query is sent as-is. The scores are
  the ones the live local corpus produced for the four unanswerable eval
  queries.
- MongoDB Atlas vector results can carry any cosine score; only the
  in-process fallback enforced RETRIEVAL_MIN_SCORE before this fix. A low
  similarity score (0.3056, the observed irrelevant top score) must not
  become evidence.

Neither input may reach the answer builder as evidence, so both search
paths plus fusion and build_answer must return the zero-evidence message.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from app.query.answer import build_answer
from app.retrieval import node_existence as node_existence_module
from app.retrieval import vector as vector_module
from app.retrieval.bm25 import bm25_search
from app.retrieval.rrf import fuse_rrf
from app.retrieval.vector import vector_search
from app.shared.constants import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL_NAME,
    EMBEDDING_MODEL_VERSION,
    ZERO_EVIDENCE_MESSAGE,
)
from neo4j import AsyncDriver

_ZEPHYR_ID = "file:5beb4d23337275837c8170e4a33798e3907b0a13a54d43ee86bc9a31e8bc2e81:0"
_AURORA_MESH_ID = (
    "file:5131c17d8d16ca1a42dad4e86dc6c4ce6230e632efecd5e547590f82da5e91dd:0"
)
_ZEPHYR_PREVIEW = (
    "ZephyrCache is an adaptive caching layer evaluated for DEP-1. It reduces "
    "Redis command volume by batching reads and using a sixty second reclaim "
    "interval. The team measured production memory before ch"
)
_ZEPHYR_NODE_ID = f"source:{_ZEPHYR_ID}"
_AURORA_MESH_NODE_ID = f"source:{_AURORA_MESH_ID}"
_AURORA_MESH_PREVIEW = (
    "AuroraMesh records immutable telemetry summaries for DEP-2 memory "
    "validation. The service batches embeddings with ONNX Runtime and keeps "
    "the same MiniLM weights. A re-embed script updates every stored"
)


def _source_row(external_id: str, preview: str, relevance: float) -> dict[str, Any]:
    return {
        "n": {"external_id": external_id, "content_preview": preview},
        "relevance": relevance,
    }


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _FakeSession:
    def __init__(self, rows_by_index: dict[str, list[dict[str, Any]]]) -> None:
        self._rows_by_index = rows_by_index

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def run(self, cypher: str, **params: Any) -> _FakeResult:
        index = str(params.get("index", ""))
        return _FakeResult(self._rows_by_index.get(index, []))


class _FakeDriver:
    def __init__(self, rows_by_index: dict[str, list[dict[str, Any]]]) -> None:
        self._rows_by_index = rows_by_index

    def session(self) -> _FakeSession:
        return _FakeSession(self._rows_by_index)


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def to_list(self, length: int | None) -> list[dict[str, Any]]:
        if length is None:
            return list(self._rows)
        return self._rows[:length]


class _FakeCollection:
    def __init__(self, atlas_documents: list[dict[str, Any]]) -> None:
        self._atlas_documents = atlas_documents

    def aggregate(self, pipeline: list[dict[str, Any]]) -> _FakeCursor:
        return _FakeCursor(self._atlas_documents)

    def find(self, query: dict[str, Any]) -> _FakeCursor:
        return _FakeCursor([])


_LABEL_PREFIX = {"Concept": "concept", "Decision": "decision", "Source": "source"}


class _FakeExistenceSession:
    """Answers the node-existence query from a fixed set of node ids."""

    def __init__(self, existing_ids: set[str]) -> None:
        self._existing_ids = existing_ids

    async def __aenter__(self) -> _FakeExistenceSession:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def run(self, cypher: str, **params: Any) -> _FakeResult:
        prefix = next(
            (
                prefix
                for label, prefix in _LABEL_PREFIX.items()
                if f":{label})" in cypher
            ),
            None,
        )
        values = params.get("values", [])
        rows = [
            {"value": value}
            for value in values
            if prefix is not None and f"{prefix}:{value}" in self._existing_ids
        ]
        return _FakeResult(rows)


class _FakeExistenceDriver:
    def __init__(self, existing_ids: set[str]) -> None:
        self._existing_ids = existing_ids

    def session(self) -> _FakeExistenceSession:
        return _FakeExistenceSession(self._existing_ids)


class _RecordingLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **fields: Any) -> None:
        self.events.append((event, fields))


def _answer_for(
    bm25_results: list[dict[str, Any]], vector_results: list[dict[str, Any]]
) -> str:
    fused = fuse_rrf(bm25_results, vector_results, k=60)
    payload = build_answer(
        fused=fused,
        query_type="FACTUAL",
        agents_used=["retrieval-hybrid"],
        llm_answer=None,
    )
    return str(payload["answer"])


def _atlas_document(node_id: str, text: str, score: float) -> dict[str, Any]:
    return {
        "neo4j_node_id": node_id,
        "content_text": text,
        "node_type": "Source",
        "score": score,
        "embedding_model": EMBEDDING_MODEL_NAME,
        "embedding_model_version": EMBEDDING_MODEL_VERSION,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("question", "rows"),
    [
        (
            "Who is Arjun Mehta?",
            [_source_row(_ZEPHYR_ID, _ZEPHYR_PREVIEW, 0.6880)],
        ),
        (
            "What is the capital of France?",
            [
                _source_row(_ZEPHYR_ID, _ZEPHYR_PREVIEW, 0.7211),
                _source_row(_AURORA_MESH_ID, _AURORA_MESH_PREVIEW, 0.0466),
            ],
        ),
        (
            "Who won the 2026 Super Bowl?",
            [_source_row(_AURORA_MESH_ID, _AURORA_MESH_PREVIEW, 0.0466)],
        ),
        (
            "What is the meaning of life?",
            [
                _source_row(_ZEPHYR_ID, _ZEPHYR_PREVIEW, 0.7211),
                _source_row(_AURORA_MESH_ID, _AURORA_MESH_PREVIEW, 0.0466),
            ],
        ),
    ],
)
async def test_out_of_scope_bm25_only_results_abstain(
    question: str, rows: list[dict[str, Any]]
) -> None:
    driver = cast(AsyncDriver, _FakeDriver({"sourceSearch": rows}))

    bm25_results = await bm25_search(question, driver=driver, top_k=10)

    assert _answer_for(bm25_results, []) == ZERO_EVIDENCE_MESSAGE


@pytest.mark.asyncio
async def test_out_of_scope_low_vector_scores_abstain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_embed_text(text: str) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS

    documents = [
        _atlas_document(_ZEPHYR_NODE_ID, _ZEPHYR_PREVIEW, 0.3056),
        _atlas_document(_AURORA_MESH_NODE_ID, _AURORA_MESH_PREVIEW, 0.2811),
    ]
    monkeypatch.setattr(vector_module, "async_embed_text", fake_embed_text)
    monkeypatch.setattr(
        vector_module, "get_embeddings_collection", lambda: _FakeCollection(documents)
    )

    vector_results = await vector_search("What is the capital of France?", top_k=10)

    assert _answer_for([], vector_results) == ZERO_EVIDENCE_MESSAGE


@pytest.mark.asyncio
async def test_out_of_scope_bm25_plus_low_vector_scores_abstain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_embed_text(text: str) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS

    driver = cast(
        AsyncDriver,
        _FakeDriver(
            {
                "sourceSearch": [
                    _source_row(_ZEPHYR_ID, _ZEPHYR_PREVIEW, 0.7211),
                    _source_row(_AURORA_MESH_ID, _AURORA_MESH_PREVIEW, 0.0466),
                ]
            }
        ),
    )
    documents = [_atlas_document(_AURORA_MESH_NODE_ID, _AURORA_MESH_PREVIEW, 0.3056)]
    monkeypatch.setattr(vector_module, "async_embed_text", fake_embed_text)
    monkeypatch.setattr(
        vector_module, "get_embeddings_collection", lambda: _FakeCollection(documents)
    )

    bm25_results = await bm25_search(
        "What is the capital of France?", driver=driver, top_k=10
    )
    vector_results = await vector_search("What is the capital of France?", top_k=10)

    assert _answer_for(bm25_results, vector_results) == ZERO_EVIDENCE_MESSAGE


@pytest.mark.asyncio
async def test_answerable_bm25_match_is_kept() -> None:
    driver = cast(
        AsyncDriver,
        _FakeDriver(
            {
                "conceptSearch": [
                    {
                        "n": {"name": "caching"},
                        "relevance": 1.5469,
                    }
                ]
            }
        ),
    )

    bm25_results = await bm25_search(
        "What caching system is mentioned for the deployment pipeline?",
        driver=driver,
        top_k=10,
    )

    assert bm25_results
    assert _answer_for(bm25_results, []) != ZERO_EVIDENCE_MESSAGE


@pytest.mark.asyncio
async def test_answerable_vector_score_above_floor_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_embed_text(text: str) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS

    text = (
        "We decided to switch auth from server sessions to JWT because "
        "cookies kept breaking"
    )
    node_id = "decision:8be25ab8642d5bf796ed892e79b3a308"
    # Atlas score (1 + raw cosine) / 2 for raw cosine 0.6356.
    documents = [_atlas_document(node_id, text, 0.8178)]
    monkeypatch.setattr(vector_module, "async_embed_text", fake_embed_text)
    monkeypatch.setattr(
        vector_module, "get_embeddings_collection", lambda: _FakeCollection(documents)
    )
    monkeypatch.setattr(
        node_existence_module,
        "get_driver",
        lambda: _FakeExistenceDriver({node_id}),
    )

    vector_results = await vector_search(
        "What auth method replaced session cookies?", top_k=10
    )

    assert vector_results
    assert _answer_for([], vector_results) != ZERO_EVIDENCE_MESSAGE


@pytest.mark.asyncio
async def test_atlas_shifted_unrelated_cosine_score_abstains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Atlas cosine score (1 + cosine) / 2: raw cosine 0.2 -> score 0.6."""

    async def fake_embed_text(text: str) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS

    documents = [_atlas_document(_ZEPHYR_NODE_ID, _ZEPHYR_PREVIEW, 0.6)]
    monkeypatch.setattr(vector_module, "async_embed_text", fake_embed_text)
    monkeypatch.setattr(
        vector_module, "get_embeddings_collection", lambda: _FakeCollection(documents)
    )
    monkeypatch.setattr(
        node_existence_module,
        "get_driver",
        lambda: _FakeExistenceDriver({_ZEPHYR_NODE_ID}),
    )

    vector_results = await vector_search("What is the capital of France?", top_k=10)

    assert _answer_for([], vector_results) == ZERO_EVIDENCE_MESSAGE


@pytest.mark.asyncio
async def test_atlas_shifted_relevant_cosine_score_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Atlas cosine score (1 + cosine) / 2: raw cosine 0.7 -> score 0.85."""

    async def fake_embed_text(text: str) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS

    node_id = "decision:8be25ab8642d5bf796ed892e79b3a308"
    text = (
        "We decided to switch auth from server sessions to JWT because "
        "cookies kept breaking"
    )
    documents = [_atlas_document(node_id, text, 0.85)]
    monkeypatch.setattr(vector_module, "async_embed_text", fake_embed_text)
    monkeypatch.setattr(
        vector_module, "get_embeddings_collection", lambda: _FakeCollection(documents)
    )
    monkeypatch.setattr(
        node_existence_module,
        "get_driver",
        lambda: _FakeExistenceDriver({node_id}),
    )

    vector_results = await vector_search(
        "What auth method replaced session cookies?", top_k=10
    )

    assert vector_results
    assert vector_results[0]["score"] == pytest.approx(0.7)
    assert _answer_for([], vector_results) != ZERO_EVIDENCE_MESSAGE


@pytest.mark.asyncio
async def test_vector_hit_without_neo4j_node_is_dropped_and_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_embed_text(text: str) -> list[float]:
        return [0.0] * EMBEDDING_DIMENSIONS

    orphan_id = "decision:doesnotexist000000000000000000"
    text = (
        "We decided to switch auth from server sessions to JWT because "
        "cookies kept breaking"
    )
    documents = [
        _atlas_document(_ZEPHYR_NODE_ID, _ZEPHYR_PREVIEW, 0.85),
        _atlas_document(orphan_id, text, 0.85),
    ]
    recording_logger = _RecordingLogger()
    monkeypatch.setattr(vector_module, "async_embed_text", fake_embed_text)
    monkeypatch.setattr(
        vector_module, "get_embeddings_collection", lambda: _FakeCollection(documents)
    )
    monkeypatch.setattr(
        node_existence_module,
        "get_driver",
        lambda: _FakeExistenceDriver({_ZEPHYR_NODE_ID}),
    )
    monkeypatch.setattr(node_existence_module, "logger", recording_logger)

    vector_results = await vector_search("What is the capital of France?", top_k=10)

    assert [item["id"] for item in vector_results] == [_ZEPHYR_NODE_ID]
    assert any(
        event == "retrieval.vector_orphan_dropped"
        and fields.get("node_id") == orphan_id
        for event, fields in recording_logger.events
    )
    payload = build_answer(
        fused=fuse_rrf([], vector_results),
        query_type="FACTUAL",
        agents_used=["retrieval-hybrid"],
        llm_answer=None,
    )
    cited = [citation["source_id"] for citation in payload["citations"]]
    assert orphan_id not in cited
