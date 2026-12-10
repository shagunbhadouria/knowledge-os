"""Integration tests for Phase 7 retrieval.

These tests require real database containers:
    - Neo4j 4.4 (NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD)
    - MongoDB 7 (MONGODB_URI)
    - Redis 7 (REDIS_URL)

Run with: pytest -m integration tests/test_phase7_integration.py
"""

from __future__ import annotations

from unittest.mock import patch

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
async def test_bm25_search_real():
    """BM25 search via Neo4j fulltext index against real data."""
    results = await bm25_search("dynamic programming", top_k=5)
    assert isinstance(results, list)


@pytest.mark.integration
async def test_bm25_search_aliases_real():
    """BM25 search on aliases index."""
    results = await bm25_search_aliases("graph", top_k=5)
    assert isinstance(results, list)


# ---------------------------------------------------------------------------
# Graph expansion integration tests (Neo4j 4.4 required)
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_expand_graph_real():
    """1-2 hop graph expansion from seed concepts."""
    results = await expand_graph(["concept_name"], hops=2, max_results=50)
    assert isinstance(results, list)


# ---------------------------------------------------------------------------
# Temporal filter unit tests (no DB required)
# ---------------------------------------------------------------------------


def test_filter_temporal_unit():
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


def test_temporal_score_adjustment_unit():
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


def test_fuse_rrf_unit():
    """RRF fusion — unit test, no DB required."""
    bm25 = [{"id": "A", "name": "Alpha"}, {"id": "B", "name": "Beta"}]
    vector = [{"id": "B", "name": "Beta"}, {"id": "C", "name": "Gamma"}]
    fused = fuse_rrf(bm25, vector)
    assert len(fused) == 3
    assert fused[0]["name"] == "Beta"


# ---------------------------------------------------------------------------
# Confidence scorer unit tests (pure Python, no DB)
# ---------------------------------------------------------------------------


def test_score_confidence_unit():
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


def test_hallucination_guard_fabricated_claim():
    """Fabricated claim with no source node should be rejected."""

    claims = ["The capital of Canada is Timbuktu"]
    source_nodes = [{"properties": {"name": "Ontario", "population": 14000000}}]
    result = check_claims(claims, source_nodes)
    # "Timbuktu" does not appear in any source property
    assert "Timbuktu" in result["rejected"] or len(result["rejected"]) > 0


def test_hallucination_guard_supported_claim():
    """Supported claim that appears in source nodes should be kept."""

    claims = ["Ontario is a province of Canada"]
    source_nodes = [{"properties": {"name": "Ontario", "population": 14000000}}]
    result = check_claims(claims, source_nodes)
    # "Ontario" appears in source properties
    assert "Ontario is a province of Canada" in result["supported"]


# ---------------------------------------------------------------------------
# retrieve_and_fuse unit test (pure Python, no DB)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_retrieve_and_fuse_unit():
    """retrieve_and_fuse end-to-end — unit test, no DB required."""
    from datetime import UTC, datetime

    from app.retrieval import retrieve_and_fuse

    result = await retrieve_and_fuse(
        "What is dynamic programming?",
        bm25_top_k=5,
        vector_top_k=5,
        k_rrf=60,
        apply_temporal=False,
        now=datetime.now(UTC),
    )
    assert result["query_type"] == "FACTUAL"
    assert isinstance(result["fused_results"], list)
    assert isinstance(result["simple_query"], bool)


# ---------------------------------------------------------------------------
# Hallucination guard mutation check
# ---------------------------------------------------------------------------


def test_hallucination_guard_mutation():
    """Mutation-check: verify the guard works correctly with token matching."""

    # With token-in-fact check: claims with matching tokens are supported
    claims = ["The user named Alice logged in"]
    source_nodes = [{"properties": {"alice": "logged in", "timestamp": 123}}]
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
async def test_chat_completion_stream_no_key():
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
async def test_retrieve_node_awaits_retrieval():
    """Retrieve node mock test."""
    from app.agents.chain import retrieve

    async def mock_raff(*args, **kwargs):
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


def test_expertise_in_edges_written():
    """Unit test: verify EXPERTISE_IN edges data structure and Cypher constant."""
    from app.database.seeds.run import _EXPERTISE_IN_EDGES, _MERGE_EXPERTISE_IN

    # Verify the correct number of edges
    assert len(_EXPERTISE_IN_EDGES) == 6

    # Verify each required edge exists by indexing into the list
    # Priya Sharma -> PostgreSQL (contribution_score 0.9)
    assert _EXPERTISE_IN_EDGES[0][0] == "Priya Sharma"
    assert _EXPERTISE_IN_EDGES[0][1] == "PostgreSQL"
    assert _EXPERTISE_IN_EDGES[0][2] == 0.9

    # Priya Sharma -> authentication (contribution_score 0.6)
    assert _EXPERTISE_IN_EDGES[1][0] == "Priya Sharma"
    assert _EXPERTISE_IN_EDGES[1][1] == "authentication"
    assert _EXPERTISE_IN_EDGES[1][2] == 0.6

    # Arjun Mehta -> authentication (contribution_score 0.8)
    assert _EXPERTISE_IN_EDGES[2][0] == "Arjun Mehta"
    assert _EXPERTISE_IN_EDGES[2][1] == "authentication"
    assert _EXPERTISE_IN_EDGES[2][2] == 0.8

    # Arjun Mehta -> deployment pipeline (contribution_score 0.7)
    assert _EXPERTISE_IN_EDGES[3][0] == "Arjun Mehta"
    assert _EXPERTISE_IN_EDGES[3][1] == "deployment pipeline"
    assert _EXPERTISE_IN_EDGES[3][2] == 0.7

    # Sam Wilson -> authentication (contribution_score 0.5)
    assert _EXPERTISE_IN_EDGES[4][0] == "Sam Wilson"
    assert _EXPERTISE_IN_EDGES[4][1] == "authentication"
    assert _EXPERTISE_IN_EDGES[4][2] == 0.5

    # Divya Rao -> dynamic programming (contribution_score 0.7)
    assert _EXPERTISE_IN_EDGES[5][0] == "Divya Rao"
    assert _EXPERTISE_IN_EDGES[5][1] == "dynamic programming"
    assert _EXPERTISE_IN_EDGES[5][2] == 0.7

    # Verify the MERGE constant contains expected patterns
    assert "EXPERTISE_IN" in _MERGE_EXPERTISE_IN
    assert "contribution_score" in _MERGE_EXPERTISE_IN
    assert "contribution_count" in _MERGE_EXPERTISE_IN
    assert "last_contribution_at" in _MERGE_EXPERTISE_IN

    # Verify entity and concept names in the constant
    assert "MATCH (e:Entity {canonical_name:" in _MERGE_EXPERTISE_IN
    assert "MATCH (c:Concept {name:" in _MERGE_EXPERTISE_IN
    assert "MERGE (e)-[r:EXPERTISE_IN]-" in _MERGE_EXPERTISE_IN
