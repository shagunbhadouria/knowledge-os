"""Tests for Phase 7a retrieval behavior.

Unit tests (no database required):
  - classifier: classify_query_type, is_simple_query
  - rrf: fuse_rrf
  - temporal_filter: filter_temporal, temporal_score_adjustment
  - vector: vector_search_with_fallback, _cosine_similarity

Integration tests (Neo4j/Mongo required) are marked with @pytest.mark.integration
and live in tests/test_phase7_integration.py (Phase 7b).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.retrieval.classifier import classify_query_type, is_simple_query
from app.retrieval.rrf import fuse_rrf
from app.retrieval.temporal_filter import filter_temporal, temporal_score_adjustment
from app.retrieval.vector import _cosine_similarity, vector_search_with_fallback

# ---------------------------------------------------------------------------
# Classifier tests
# ---------------------------------------------------------------------------


def test_classify_query_type_causal() -> None:
    assert classify_query_type("Why did we move to MongoDB?") == "CAUSAL"
    assert classify_query_type("What caused the outage?") == "CAUSAL"


def test_classify_query_type_temporal() -> None:
    assert classify_query_type("When was this decided?") == "TEMPORAL"
    assert classify_query_type("Since when has this been the policy?") == "TEMPORAL"


def test_classify_query_type_semantic() -> None:
    assert classify_query_type("What is dynamic programming?") == "FACTUAL"
    assert classify_query_type("Tell me about graphs") == "FACTUAL"


def test_classify_query_type_list() -> None:
    # List phrases have no dedicated rule; queries fall through to the
    # FACTUAL default (the "unknown" return has been removed).
    assert classify_query_type("List all concepts") == "FACTUAL"
    assert classify_query_type("Show me the experts") == "EXPERTISE"


def test_classify_who_knows_and_who_owns_as_expertise() -> None:
    assert classify_query_type("Who knows about Kubernetes?") == "EXPERTISE"
    assert classify_query_type("Who owns the billing service?") == "EXPERTISE"


def test_classify_query_type_unknown() -> None:
    assert classify_query_type("hello world") == "FACTUAL"


def test_classify_query_type_case_sensitivity() -> None:
    # classify_query_type returns uppercase; retrieve_and_fuse compares lowercase
    # This test verifies the .lower() fix in __init__.py works correctly
    from app.retrieval.classifier import classify_query_type

    assert classify_query_type("WHY did we move") == "CAUSAL"
    assert classify_query_type("WHEN was this") == "TEMPORAL"
    assert classify_query_type("WHAT is this") == "FACTUAL"
    assert classify_query_type("EXPERT on that") == "EXPERTISE"
    assert classify_query_type("COMPARE these") == "COMPLEX"


def test_is_simple_query() -> None:
    assert is_simple_query("What is PostgreSQL?") is True
    assert is_simple_query("List all concepts") is True
    # "Since when?" is TEMPORAL. is_simple_query()'s contract is
    # FACTUAL-only: causal/temporal/expertise/complex queries always go
    # through the Phase 8 agent pipeline.
    assert is_simple_query("Since when?") is False


# ---------------------------------------------------------------------------
# RRF tests
# ---------------------------------------------------------------------------


def test_fuse_rrf_basic() -> None:
    bm25 = [{"id": "A", "name": "Alpha"}, {"id": "B", "name": "Beta"}]
    vector = [{"id": "B", "name": "Beta"}, {"id": "C", "name": "Gamma"}]

    fused = fuse_rrf(bm25, vector)
    assert len(fused) == 3
    # B appears in both lists, so it should rank highest
    assert fused[0]["name"] == "Beta"
    assert "fused_score" in fused[0]


def test_fuse_rrf_single_list() -> None:
    bm25 = [{"id": "A", "name": "Alpha"}]
    vector: list[dict[str, object]] = []

    fused = fuse_rrf(bm25, vector)
    assert len(fused) == 1
    assert fused[0]["name"] == "Alpha"


def test_fuse_rrf_empty() -> None:
    assert fuse_rrf([], []) == []


# ---------------------------------------------------------------------------
# Temporal filter tests
# ---------------------------------------------------------------------------


def test_filter_temporal_removes_outdated() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)
    results: list[dict[str, Any]] = [
        {
            "id": "A",
            "name": "Alpha",
            "valid_until": None,
            "valid_from": "2026-01-01T00:00:00+00:00",
        },
        {
            "id": "B",
            "name": "Beta",
            "valid_until": "2026-05-01T00:00:00+00:00",
            "valid_from": "2026-01-01T00:00:00+00:00",
        },
    ]

    filtered = filter_temporal(results, now=now)
    assert len(filtered) == 1
    assert filtered[0]["name"] == "Alpha"


def test_filter_temporal_sorts_by_valid_from() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)
    results: list[dict[str, Any]] = [
        {
            "id": "A",
            "name": "Alpha",
            "valid_until": None,
            "valid_from": "2026-01-01T00:00:00+00:00",
        },
        {
            "id": "B",
            "name": "Beta",
            "valid_until": None,
            "valid_from": "2026-03-01T00:00:00+00:00",
        },
    ]

    filtered = filter_temporal(results, now=now)
    assert filtered[0]["name"] == "Beta"  # most recent first


def test_temporal_score_adjustment() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)
    results: list[dict[str, Any]] = [
        {
            "id": "A",
            "name": "Alpha",
            "valid_from": "2026-01-01T00:00:00+00:00",
            "fused_score": 1.0,
        },
    ]

    adjusted = temporal_score_adjustment(results, now=now, decay_days=365)
    assert "temporal_score" in adjusted[0]
    assert adjusted[0]["temporal_score"] < 1.0  # decay applied


# ---------------------------------------------------------------------------
# Vector search with fallback tests
# ---------------------------------------------------------------------------


def test_cosine_similarity_identical() -> None:
    import numpy as np

    a = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    b = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    assert _cosine_similarity(a, b) == pytest.approx(1.0)


def test_cosine_similarity_orthogonal() -> None:
    import numpy as np

    a = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    b = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    assert _cosine_similarity(a, b) == pytest.approx(0.0)


def test_fuse_rrf_identifies_items_by_id_not_by_hashing_the_dict() -> None:
    from app.retrieval.results import RetrievalResultError

    # A node property list used to reach hash(frozenset(item.items())) and
    # raise "unhashable type: 'list'". A missing id must now raise a typed
    # error instead, and a list-valued property must not matter.
    with pytest.raises(RetrievalResultError):
        fuse_rrf([{"name": "MongoDB", "aliases": ["Mongo"]}], [])

    fused = fuse_rrf(
        [{"id": "A", "aliases": ["a", "b"]}],
        [{"id": "A", "aliases": ["a", "b"]}],
    )
    assert [item["id"] for item in fused] == ["A"]


def test_vector_search_with_fallback_empty() -> None:
    import asyncio

    result = asyncio.run(vector_search_with_fallback("test", stored_vectors=None))
    assert result == []


def test_vector_search_with_fallback_results() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    # Use 384-d vectors to match the model's embedding dimension
    import numpy as np

    dim = 384
    query_vec = np.zeros(dim, dtype=np.float32)
    query_vec[0] = 1.0
    a_vec = query_vec.copy()  # similarity 1.0
    b_vec = np.zeros(dim, dtype=np.float32)
    b_vec[0] = 0.9
    b_vec[1] = 0.1  # high similarity to the query vector
    c_vec = np.zeros(dim, dtype=np.float32)
    c_vec[1] = 1.0  # orthogonal -> filtered by the relevance floor

    vectors = [
        {"id": "A", "embedding": a_vec.tolist(), "text": "alpha"},
        {"id": "B", "embedding": b_vec.tolist(), "text": "beta"},
        {"id": "C", "embedding": c_vec.tolist(), "text": "gamma"},
    ]

    with patch(
        "app.retrieval.vector.async_embed_text",
        new=AsyncMock(return_value=query_vec.tolist()),
    ):
        result = asyncio.run(
            vector_search_with_fallback("alpha", stored_vectors=vectors, top_k=2)
        )
    assert len(result) == 2
    # The most similar should be "alpha" (id A)
    assert result[0]["id"] == "A"
    assert result[0]["text"] == "alpha"
    # Ranked by score, best first: the top entry never scores below the next.
    assert result[0]["score"] >= result[1]["score"]
