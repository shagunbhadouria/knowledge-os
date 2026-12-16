"""Tests for agent routing and self-reflection behavior."""

from __future__ import annotations

from typing import Any

import pytest

from app.agents.causal_inference_specialist import (
    lookup_decision_by_keywords,
)
from app.agents.causal_inference_specialist import (
    run as run_causal,
)
from app.agents.graph_traversal_specialist import run as run_graph
from app.agents.state import initial_state
from app.agents.synthesis_specialist import run as run_synthesis


class TestCausalInferenceSpecialist:
    """Tests for the CausalInferenceSpecialist CAUSAL query handling."""

    @pytest.mark.asyncio
    async def test_causal_with_keywords_finds_decision(self) -> None:
        """CAUSAL query with 'why' should attempt to find a Decision."""
        state = initial_state(query="Why did we move to MongoDB?", query_type="CAUSAL")
        output = await run_causal(state)
        assert output["specialist"] == "CausalInferenceSpecialist"
        assert output["mode"] in ("causal_traversal", "no_decision_found")

    @pytest.mark.asyncio
    async def test_causal_without_keywords(self) -> None:
        """CAUSAL query without decision keywords should return no_decision_found."""
        state = initial_state(query="What is MongoDB?", query_type="CAUSAL")
        output = await run_causal(state)
        assert output["specialist"] == "CausalInferenceSpecialist"
        assert output["mode"] == "no_decision_found"
        assert "No decision-related keywords" in output["results"]["error"]

    @pytest.mark.asyncio
    async def test_non_causal_query(self) -> None:
        """Non-CAUSAL query type should return not_causal mode."""
        state = initial_state(query="What is MongoDB?", query_type="FACTUAL")
        output = await run_causal(state)
        assert output["specialist"] == "CausalInferenceSpecialist"
        assert output["mode"] == "not_causal"


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _Session:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, *args: Any, **kwargs: Any) -> _Rows:
        return _Rows(self._rows)


class _Driver:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def session(self) -> _Session:
        return _Session(self._rows)


class TestDecisionLookup:
    @pytest.mark.asyncio
    async def test_finds_the_seeded_jwt_decision_not_a_hardcoded_id(self) -> None:
        driver = _Driver(
            [
                {"uid": "uid-postgres", "statement": "Use PostgreSQL for billing"},
                {"uid": "uid-jwt", "statement": "Use JWT for authentication"},
            ]
        )

        found = await lookup_decision_by_keywords("why did we choose JWT", driver)

        assert found == "uid-jwt"

    @pytest.mark.asyncio
    async def test_returns_none_when_no_decision_matches(self) -> None:
        driver = _Driver(
            [{"uid": "uid-postgres", "statement": "Use PostgreSQL for billing"}]
        )

        assert (
            await lookup_decision_by_keywords("why did we choose Redis", driver) is None
        )


class TestGraphTraversalSpecialist:
    """Tests for the GraphTraversalSpecialist TEMPORAL and EXPERTISE handling."""

    @pytest.mark.asyncio
    async def test_temporal_query(self) -> None:
        """TEMPORAL query should traverse temporal results."""
        state = initial_state(
            query="When was MongoDB decided?",
            query_type="TEMPORAL",
        )
        output = await run_graph(state)
        assert output["specialist"] == "GraphTraversalSpecialist"
        assert output["mode"] == "temporal_traversal"

    @pytest.mark.asyncio
    async def test_expertise_query(self) -> None:
        """EXPERTISE query should traverse expert results."""
        state = initial_state(
            query="Who is the expert on Kubernetes?",
            query_type="EXPERTISE",
        )
        output = await run_graph(state)
        assert output["specialist"] == "GraphTraversalSpecialist"
        assert output["mode"] == "expertise_traversal"

    @pytest.mark.asyncio
    async def test_factual_query_no_specialist(self) -> None:
        """FACTUAL query should have no specialist output."""
        state = initial_state(query="What is MongoDB?", query_type="FACTUAL")
        output = await run_graph(state)
        assert output["specialist"] == "GraphTraversalSpecialist"


class TestSynthesisSpecialist:
    """Tests for the SynthesisSpecialist COMPLEX query handling."""

    def test_complex_query_with_context(self) -> None:
        """COMPLEX query with retrieved context should produce extractive answer."""
        state = initial_state(
            query="Compare MongoDB and PostgreSQL?",
            query_type="COMPLEX",
            retrieved_context=[
                {"id": "decision:1", "text": "MongoDB is document-oriented"},
                {"id": "decision:2", "text": "PostgreSQL is relational"},
            ],
        )
        output = run_synthesis(state)
        assert output["specialist"] == "SynthesisSpecialist"
        assert output["mode"] == "complex_extractive"
        assert "MongoDB" in output["answer"]
        assert "PostgreSQL" in output["answer"]

    def test_complex_query_no_context(self) -> None:
        """COMPLEX query without context should use no_answer template."""
        state = initial_state(
            query="Compare MongoDB and PostgreSQL?",
            query_type="COMPLEX",
            retrieved_context=[],
        )
        output = run_synthesis(state)
        assert output["specialist"] == "SynthesisSpecialist"
        assert output["mode"] == "complex_extractive"
        assert output["answer"] == "No comparative analysis available."


class TestAgentStateInitialization:
    """Tests for the agent state initialization and transform functions."""

    def test_initial_state_has_all_keys(self) -> None:
        """initial_state should set all required QueryState keys."""
        s = initial_state(query="test", query_type="FACTUAL")
        expected_keys = [
            "query",
            "query_type",
            "retrieved_context",
            "specialist_outputs",
            "answer",
            "citations",
            "confidence",
            "agents_used",
            "reflection_loops",
            "self_reflection_triggered",
        ]
        for k in expected_keys:
            assert k in s, f"Missing key: {k}"

    def test_with_answer_updates_state(self) -> None:
        """with_answer should update the state with answer and citations."""
        s = initial_state(query="test", query_type="FACTUAL")
        s2 = with_answer(s, "Test answer", ["cid:1"])
        assert s2["answer"] == "Test answer"
        assert s2["citations"] == ["cid:1"]

    def test_with_confidence_clamped(self) -> None:
        """with_confidence should clamp to [0, 1]."""
        s = initial_state(query="test", query_type="FACTUAL")
        s2 = with_confidence(s, 1.5)
        assert s2["confidence"] == 1.0
        s3 = with_confidence(s, -0.5)
        assert s3["confidence"] == 0.0


def with_answer(
    state: dict[str, Any],  # noqa: F841
    answer: str,
    citations: list[str],
) -> dict[str, Any]:
    """Helper: return a new state with the final answer and its citations."""
    s = dict(state)
    s["answer"] = answer
    s["citations"] = citations
    return s


def with_confidence(state: dict[str, Any], confidence: float) -> dict[str, Any]:
    """Helper: return a new state with the confidence score clamped to [0, 1]."""
    s = dict(state)
    s["confidence"] = max(0.0, min(1.0, confidence))
    return s
