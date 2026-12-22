"""Integration tests for Phase 7 retrieval.

These tests require real database containers:
    - Neo4j 4.4 (NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD)
    - MongoDB 7 (MONGODB_URI)
    - Redis 7 (REDIS_URL)

Run with: pytest -m integration tests/test_phase7_integration.py
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from app.config import get_settings
from app.retrieval.bm25 import bm25_search, bm25_search_aliases
from app.retrieval.confidence_scorer import score_confidence
from app.retrieval.graph_expansion import expand_graph
from app.retrieval.hallucination_guard import check_claims
from app.retrieval.rrf import fuse_rrf
from app.retrieval.temporal_filter import filter_temporal, temporal_score_adjustment
from app.shared.llm_client import LLMUnavailableError, chat_completion_stream

# ---------------------------------------------------------------------------
# BM25 integration tests (Neo4j 4.4 required)
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_bm25_search_finds_the_seeded_concept() -> None:
    """A seeded Concept name comes back with its id and text."""

    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()

    results = await bm25_search("MongoDB", top_k=5)

    ids = {item["id"] for item in results}
    assert "concept:MongoDB" in ids, results
    assert all(item["text"] for item in results)


@pytest.mark.integration
async def test_bm25_search_finds_a_decision_statement() -> None:
    """A Decision statement is searchable, not only Concept names."""

    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()

    results = await bm25_search("events service", top_k=10)

    decision_hits = [item for item in results if item["node_type"] == "Decision"]
    assert decision_hits, results
    assert decision_hits[0]["id"].startswith("decision:")
    assert "MongoDB" in decision_hits[0]["text"]


@pytest.mark.integration
async def test_bm25_search_aliases_returns_concepts_only() -> None:
    """The alias helper filters to Concept results."""

    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()

    results = await bm25_search_aliases("MongoDB", top_k=5)

    assert results, "the seeded concept must be found by its name"
    assert all(item["node_type"] == "Concept" for item in results)


# ---------------------------------------------------------------------------
# Graph expansion integration tests (Neo4j 4.4 required)
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_expand_graph_real() -> None:
    """1-2 hop expansion reaches the Concepts and the Decision around MongoDB."""
    from app.database.schema import apply_schema
    from app.database.seeds.run import run_seed

    await apply_schema()
    await run_seed()

    results = await expand_graph(["MongoDB"], hops=2, max_results=50)

    names = {item["name"] for item in results if isinstance(item.get("name"), str)}
    statements = [
        item["statement"] for item in results if isinstance(item.get("statement"), str)
    ]
    assert names, results
    assert "MongoDB" not in names
    # The seed links the Decision that caused MongoDB to the Concept.
    assert any("MongoDB" in statement for statement in statements), results


# ---------------------------------------------------------------------------
# Temporal filter unit tests (no DB required)
# ---------------------------------------------------------------------------


def test_filter_temporal_unit() -> None:
    """Temporal filter — unit test, no DB required."""
    from datetime import UTC, datetime

    now = datetime(2026, 6, 1, tzinfo=UTC)
    short_results: list[dict[str, object]] = [
        {
            "id": "A",
            "name": "Alpha",
            "valid_until": None,
            "valid_from": "2026-01-01T00:00:00+00:00",
        },  # noqa: E501
        {
            "id": "B",
            "name": "Beta",
            "valid_until": "2026-05-01T00:00:00+00:00",
            "valid_from": "2026-01-01T00:00:00+00:00",
        },  # noqa: E501
    ]
    filtered = filter_temporal(short_results, now=now)
    assert len(filtered) == 1
    assert filtered[0]["name"] == "Alpha"


def test_temporal_score_adjustment_unit() -> None:
    """Temporal score adjustment — unit test, no DB required."""
    from datetime import UTC, datetime

    now = datetime(2026, 6, 1, tzinfo=UTC)
    short_results: list[dict[str, object]] = [
        {
            "id": "A",
            "name": "Alpha",
            "valid_from": "2026-01-01T00:00:00+00:00",
            "fused_score": 1.0,
        },  # noqa: E501
    ]
    adjusted = temporal_score_adjustment(short_results, now=now, decay_days=365)
    assert "temporal_score" in adjusted[0]
    assert adjusted[0]["temporal_score"] < 1.0


# ---------------------------------------------------------------------------
# RRF unit tests (pure Python, no DB)
# ---------------------------------------------------------------------------


def test_fuse_rrf_unit() -> None:
    """RRF fusion — unit test, no DB required."""
    bm25 = [{"id": "A", "name": "Alpha"}, {"id": "B", "name": "Beta"}]
    vector = [{"id": "B", "name": "Beta"}, {"id": "C", "name": "Gamma"}]
    fused = fuse_rrf(bm25, vector)
    assert len(fused) == 3
    assert fused[0]["name"] == "Beta"


# ---------------------------------------------------------------------------
# Confidence scorer unit tests (pure Python, no DB)
# ---------------------------------------------------------------------------


def test_score_confidence_unit() -> None:
    """Confidence scoring unit tests — no DB required."""

    # baseline
    s = score_confidence()
    assert 0.0 <= s <= 1.0

    # with sources
    s = score_confidence(source_count=3)
    assert 0.0 <= s <= 1.0

    # with verified
    s = score_confidence(source_count=2, verified=True)
    assert 0.0 <= s <= 1.0

    # with contradictions
    s = score_confidence(source_count=2, contradiction_count=3)
    assert 0.0 <= s <= 1.0

    # with recency
    s = score_confidence(source_count=2, recency_days=365)
    assert 0.0 <= s <= 1.0


# ---------------------------------------------------------------------------
# Hallucination guard unit tests (pure Python, no DB)
# ---------------------------------------------------------------------------


def test_hallucination_guard_fabricated_claim() -> None:
    """Fabricated claim with no source node should be rejected."""

    claims = ["The capital of Canada is Timbuktu"]
    source_nodes = [{"properties": {"name": "Ontario", "population": 14000000}}]
    result = check_claims(claims, source_nodes)
    # "Timbuktu" does not appear in any source property
    assert "Timbuktu" in result["rejected"] or len(result["rejected"]) > 0


def test_hallucination_guard_supported_claim() -> None:
    """Supported claim that appears in source nodes should be kept."""

    claims = ["Ontario is a province of Canada"]
    source_nodes = [
        {"properties": {"name": "Ontario", "country": "Canada", "population": 14}}
    ]
    result = check_claims(claims, source_nodes)
    # "Ontario" appears in source properties
    assert "Ontario is a province of Canada" in result["supported"]


# ---------------------------------------------------------------------------
# retrieve_and_fuse unit test (pure Python, no DB)
# ---------------------------------------------------------------------------


def _item(
    node_id: str, node_type: str, text: str, **props: object
) -> dict[str, object]:
    from app.retrieval.results import make_item

    return make_item(
        node_id=node_id,
        node_type=node_type,
        text=text,
        score=1.0,
        origin="bm25",
        properties=dict(props),
    )


async def _passthrough_enrich(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return items


@pytest.mark.asyncio
async def test_retrieve_and_fuse_returns_the_injected_results() -> None:
    """RRF over known search output: exact ids, in the expected order."""

    from app.retrieval import retrieve_and_fuse

    bm25 = [_item("concept:MongoDB", "Concept", "MongoDB")]
    vector = [_item("decision:d1", "Decision", "Move to MongoDB")]

    with (
        patch("app.retrieval.bm25_search", new=AsyncMock(return_value=bm25)),
        patch("app.retrieval.vector_search", new=AsyncMock(return_value=vector)),
        # Step 3 (v3-3): FACTUAL queries now expand from the graph, so stub
        # expansion in this DB-less unit test (mirrors the causal case below).
        patch("app.retrieval.expand_from_items", new=AsyncMock(return_value=[])),
        # Node property enrichment reads Neo4j; this unit test has no DB.
        patch("app.retrieval.enrich_node_properties", new=_passthrough_enrich),
    ):
        result = await retrieve_and_fuse("What is MongoDB?", now=datetime.now(UTC))

    assert [item["id"] for item in result["fused_results"]] == [
        "concept:MongoDB",
        "decision:d1",
    ]
    assert result["query_type"] == "FACTUAL"
    assert all("fused_score" in item for item in result["fused_results"])


@pytest.mark.asyncio
async def test_temporal_filter_drops_superseded_nodes_only_for_factual() -> None:
    """Blueprint 8.2: outdated nodes go for current-state queries, not history."""

    from app.retrieval import retrieve_and_fuse

    node = _item(
        "decision:old",
        "Decision",
        "Move to PostgreSQL",
        valid_until="2020-01-01T00:00:00+00:00",
        valid_from="2019-01-01T00:00:00+00:00",
    )

    async def searches(question: str, **_: object) -> list[dict[str, object]]:
        return [node]

    with (
        patch("app.retrieval.bm25_search", new=searches),
        patch("app.retrieval.vector_search", new=AsyncMock(return_value=[])),
        # A CAUSAL query expands from the graph. Expansion starts from a
        # Decision now, so it would reach Neo4j; this unit test has no DB.
        patch("app.retrieval.expand_from_items", new=AsyncMock(return_value=[])),
        patch("app.retrieval.enrich_node_properties", new=_passthrough_enrich),
    ):
        factual = await retrieve_and_fuse("What is PostgreSQL?")
        causal = await retrieve_and_fuse("Why did we move to PostgreSQL?")

    assert factual["query_type"] == "FACTUAL"
    assert factual["fused_results"] == []
    assert causal["query_type"] == "CAUSAL"
    assert [item["id"] for item in causal["fused_results"]] == ["decision:old"]


@pytest.mark.asyncio
async def test_stream_reuses_the_query_answer_and_keeps_whitespace() -> None:
    """One answer pipeline: the stream serves the answer /query built."""

    from app.query import streaming

    answer = "Line one  with   spaces\nLine two"
    payload = {
        "answer": answer,
        "citations": [{"source_id": "concept:MongoDB", "excerpt": "MongoDB"}],
        "confidence": 0.7,
        "confidence_breakdown": {"source_count": 1},
        "query_type": "FACTUAL",
        "agents_used": ["retrieval-hybrid"],
        "fused_results": [],
        "guard": {"claims_checked": 2, "claims_rejected": 0},
    }

    with patch("app.query.service.process_query", new=AsyncMock(return_value=payload)):
        events = [line async for line in streaming.stream_query("what is MongoDB")]

    parsed = [json.loads(line[len("data: ") :]) for line in events]
    tokens = "".join(event["text"] for event in parsed if event["event"] == "token")
    complete = next(event for event in parsed if event["event"] == "complete")

    assert tokens == answer
    assert complete["answer"] == answer
    assert complete["confidence_breakdown"] == {"source_count": 1}


def test_guard_rejects_a_fabrication_that_shares_ordinary_words() -> None:
    claim = "The team decided that Oracle will replace Neo4j"
    nodes = [
        {
            "properties": {
                "name": "team wiki",
                "content_preview": "The team decided to write its docs on the wiki",
            }
        }
    ]

    assert check_claims([claim], nodes)["rejected"] == [claim]


def test_guard_splits_sentences_and_keeps_only_supported_ones() -> None:
    from app.retrieval.hallucination_guard import guard_answer

    answer = "MongoDB stores events. Oracle will replace Neo4j."
    nodes = [
        {"properties": {"name": "MongoDB", "content_preview": "MongoDB stores events"}}
    ]

    guarded = guard_answer(answer, nodes)

    assert "MongoDB stores events" in guarded["filtered_answer"]
    assert "Oracle" not in guarded["filtered_answer"]


# ---------------------------------------------------------------------------
# Hallucination guard mutation check
# ---------------------------------------------------------------------------


def test_hallucination_guard_mutation() -> None:
    """Mutation-check: verify the guard works correctly with token matching."""

    # With token-in-fact check: claims with matching tokens are supported
    claims = ["The user named Alice logged in"]
    source_nodes = [{"properties": {"user": "Alice", "action": "logged in"}}]
    result = check_claims(claims, source_nodes)
    # "Alice" appears in source properties
    assert "Alice" in result["supported"][0]

    # Supported + rejected counts are consistent
    total = len(result["supported"]) + len(result["rejected"])
    assert total > 0


# ---------------------------------------------------------------------------
# Unit test: chat_completion_stream raises LLMUnavailableError when no key
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chat_completion_stream_no_key() -> None:
    """Unit test: chat_completion_stream raises LLMUnavailableError when no key."""

    with patch.object(get_settings(), "nvidia_api_key", None):
        with pytest.raises(LLMUnavailableError):
            async for _chunk in chat_completion_stream(
                model="llama3",
                messages=[{"role": "user", "content": "test"}],
                max_tokens=10,
            ):
                pass


# ---------------------------------------------------------------------------
# Unit test: retrieve node awaits retrieval (mock retrieve_and_fuse)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retrieve_node_awaits_retrieval() -> None:
    """Retrieve node mock test."""
    from app.agents.chain import retrieve

    async def mock_raff(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "query_type": "FACTUAL",
            "fused_results": [{"id": "A", "text": "test result"}],
            "temporal_score_adjustment_applied": False,
            "simple_query": True,
        }

    import app.retrieval

    app.retrieval.retrieve_and_fuse = mock_raff

    state = {"query": "test query", "retrieved_context": None}
    result = await retrieve(state)

    # Verify the result has the fused context set
    assert result["retrieved_context"] == [{"id": "A", "text": "test result"}]


# ---------------------------------------------------------------------------
# Unit test: expertise IN edges writing step
# ---------------------------------------------------------------------------


def test_expertise_in_edges_written() -> None:
    """Unit test: verify EXPERTISE_IN edges data structure and Cypher constant."""
    from app.database.seeds.run import _EXPERTISE_IN_EDGES, _MERGE_EXPERTISE_IN

    # Verify the correct number of edges
    assert len(_EXPERTISE_IN_EDGES) == 7

    # (entity, concept, contribution_score) for each seeded edge
    expected = [
        ("Priya Sharma", "PostgreSQL", 90.0),
        ("Priya Sharma", "MongoDB", 70.0),
        ("Priya Sharma", "Google OAuth", 60.0),
        ("Arjun Mehta", "JWT auth", 80.0),
        ("Arjun Mehta", "deployment pipeline", 70.0),
        ("Sam Wilson", "JWT auth", 50.0),
        ("Divya Rao", "Google OAuth", 40.0),
    ]
    actual = [(e[0], e[1], e[2]) for e in _EXPERTISE_IN_EDGES]
    assert actual == expected

    # Verify the MERGE constant contains expected patterns
    assert "EXPERTISE_IN" in _MERGE_EXPERTISE_IN
    assert "contribution_score" in _MERGE_EXPERTISE_IN
    assert "contribution_count" in _MERGE_EXPERTISE_IN
    assert "last_contribution_at" in _MERGE_EXPERTISE_IN

    # Verify entity and concept names in the constant
    assert "MATCH (e:Entity {canonical_name:" in _MERGE_EXPERTISE_IN
    assert "MATCH (c:Concept {name:" in _MERGE_EXPERTISE_IN
    assert "MERGE (e)-[r:EXPERTISE_IN]-" in _MERGE_EXPERTISE_IN
