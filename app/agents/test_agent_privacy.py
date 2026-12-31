"""Agent evidence paths must keep the unvetted marker."""

from __future__ import annotations

from typing import Any

import pytest

from app.agents import chain
from app.agents.graph_traversal_specialist import _traverse_temporal
from app.shared.llm_privacy import filter_to_llm


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _Driver:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def session(self) -> _Session:
        return _Session(self._rows)


class _Session:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, cypher: str, **kwargs: Any) -> _Rows:
        return _Rows(self._rows)


async def test_agent_retrieve_node_keeps_unvetted_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_retrieve(query: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "fused_results": [
                {
                    "id": "source:raw",
                    "node_type": "Source",
                    "text": "UNVETTED AGENT CANARY",
                    "properties": {"unvetted": True},
                }
            ]
        }

    monkeypatch.setattr("app.retrieval.retrieve_and_fuse", fake_retrieve)
    state = await chain.retrieve({"query": "question"})

    ctx = state["retrieved_context"]
    assert ctx[0]["properties"]["unvetted"] is True
    assert await filter_to_llm(ctx) == []


async def test_temporal_specialist_result_keeps_unvetted_marker() -> None:
    driver = _Driver(
        [
            {
                "name": "Unvetted Concept",
                "valid_from": None,
                "valid_until": None,
                "source_count": 1,
                "unvetted": True,
            }
        ]
    )

    result = await _traverse_temporal("when", driver)

    assert result["temporal_results"][0]["unvetted"] is True
    assert await filter_to_llm(result["temporal_results"]) == []
