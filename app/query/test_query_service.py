"""Tests for the agent-path query pipeline (no DB, no Redis, no LLM).

Regression cover for POST /api/v1/query returning answer "" with
citations []: the pipeline started from an empty retrieved_context, so
nothing was formatted and the Phase 7 else-branch answered with
"No specific concepts found.", which the guard then stripped to "".
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, patch

from app.query import service
from app.shared.constants import ZERO_EVIDENCE_MESSAGE

_PG_NODE: dict[str, Any] = {
    "id": "PostgreSQL",
    "name": "PostgreSQL",
    "aliases": ["Postgres", "psql"],
    "confidence_score": 0.9,
}
_MONGO_NODE: dict[str, Any] = {
    "id": "MongoDB",
    "name": "MongoDB",
    "aliases": ["Mongo"],
    "confidence_score": 0.85,
}

_FakeRetrieval = Callable[..., Awaitable[dict[str, Any]]]


def _retrieval(query_type: str, *nodes: dict[str, Any]) -> _FakeRetrieval:
    """Build a stand-in for retrieve_and_fuse that returns *nodes*."""

    async def _fake_retrieval(question: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "query_type": query_type,
            "fused_results": list(nodes),
            "simple_query": False,
        }

    return _fake_retrieval


def _patches(retrieval: _FakeRetrieval) -> Any:
    """Patch retrieval and the Redis publish (no Redis in unit tests)."""
    return (
        patch.object(service, "retrieve_and_fuse", new=retrieval),
        patch.object(service, "_publish_agent_status", new=AsyncMock()),
    )


async def test_causal_question_answers_from_retrieved_nodes() -> None:
    retrieval, publish = _patches(_retrieval("CAUSAL", _PG_NODE, _MONGO_NODE))
    with retrieval, publish:
        result = await service.process_query_agent_pipeline(
            "why did we move away from PostgreSQL", query_type="CAUSAL"
        )

    formatted = result["formatted_output"]
    assert formatted["answer"]
    assert formatted["answer"] != ZERO_EVIDENCE_MESSAGE
    assert [c["source_id"] for c in formatted["citations"]] == [
        "PostgreSQL",
        "MongoDB",
    ]
    assert formatted["query_type"] == "CAUSAL"
    assert formatted["confidence"] > 0
    assert "CausalInferenceSpecialist" in formatted["agents_used"]
    assert "retrieval-phase7" not in formatted["agents_used"]
    assert result["retrieved_context"] == [_PG_NODE, _MONGO_NODE]


async def test_zero_retrieval_returns_zero_evidence_message() -> None:
    retrieval, publish = _patches(_retrieval("CAUSAL"))
    with retrieval, publish:
        result = await service.process_query_agent_pipeline(
            "why did we move away from PostgreSQL", query_type="CAUSAL"
        )

    formatted = result["formatted_output"]
    assert formatted["answer"] == ZERO_EVIDENCE_MESSAGE
    assert formatted["citations"] == []
    assert formatted["confidence"] == 0.0


async def test_expertise_question_answers_from_retrieved_nodes() -> None:
    retrieval, publish = _patches(_retrieval("EXPERTISE", _MONGO_NODE))
    with retrieval, publish:
        result = await service.process_query_agent_pipeline(
            "who knows about MongoDB", query_type="EXPERTISE"
        )

    formatted = result["formatted_output"]
    assert formatted["answer"]
    assert formatted["answer"] != ZERO_EVIDENCE_MESSAGE
    assert [c["source_id"] for c in formatted["citations"]] == ["MongoDB"]
    assert formatted["query_type"] == "EXPERTISE"
    assert "GraphTraversalSpecialist" in formatted["agents_used"]
    assert "retrieval-phase7" not in formatted["agents_used"]
