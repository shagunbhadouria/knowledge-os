"""Integration tests for Phase 7 retrieval.

These tests require real database containers:
    - Neo4j 4.4 (NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD)
    - MongoDB 7 (MONGODB_URI)
    - Redis 7 (REDIS_URL)

Run with: pytest -m integration tests/test_phase7_integration.py
"""

from __future__ import annotations

import pytest
from app.retrieval.bm25 import bm25_search, bm25_search_aliases
from app.retrieval.confidence_scorer import score_confidence
from app.retrieval.graph_expansion import expand_graph
from app.retrieval.hallucination_guard import check_claims
from app.retrieval.rrf import fuse_rrf
from app.retrieval.temporal_filter import filter_temporal, temporal_score_adjustment

# ---------------------------------------------------------------------------
# BM25 integration tests (Neo4j 4.4 required)
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.needs_neo4j
async def test_bm25_search_real():
    """BM25 search via Neo4j fulltext index against real data."""
    results = await bm25_search("dynamic programming", top_k=5)
    assert isinstance(results, list)


@pytest.mark.integration
@pytest.mark.needs_neo4j
async def test_bm25_search_aliases_real():
    """BM25 search on aliases index."""
    results = await bm25_search_aliases("graph", top_k=5)
    assert isinstance(results, list)


# ---------------------------------------------------------------------------
# Graph expansion integration tests (Neo4j 4.4 required)
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.needs_neo4j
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
    assert result["query_type"] in ("FACTUAL", "semantic", "unknown")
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
    assert "Alice" in result["supported"][0]

    # Supported + rejected counts are consistent
    total = len(result["supported"]) + len(result["rejected"])
    assert total > 0
