"""Expert queries must answer from EXPERTISE_IN, with scores and privacy."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from app.agents.graph_traversal_specialist import (
    _expert_concept,
    _traverse_expertise,
)
from app.graph import repository
from app.graph.relationship_repository import list_experts_for_concept
from app.query import service
from app.shared.constants import ZERO_EVIDENCE_MESSAGE
from app.shared.llm_privacy import filter_to_llm

_PG_NODE: dict[str, Any] = {
    "id": "concept:PostgreSQL",
    "node_type": "Concept",
    "text": "PostgreSQL",
    "properties": {"name": "PostgreSQL"},
}


class _Repo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.calls: list[str] = []

    async def find_experts_for_concept(self, concept_name: str) -> list[dict[str, Any]]:
        self.calls.append(concept_name)
        return list(self.rows)


def _retrieval(query_type: str, *nodes: dict[str, Any]) -> Any:
    async def _fake_retrieval(question: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "query_type": query_type,
            "fused_results": list(nodes),
            "simple_query": False,
        }

    return _fake_retrieval


async def test_exact_question_returns_ranked_experts_with_scores_and_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo(
        [
            {
                "entity_name": "Priya Sharma",
                "contribution_score": 90.0,
                "contribution_count": 3,
                "unvetted": False,
            },
            {
                "entity_name": "Arjun Mehta",
                "contribution_score": 40.0,
                "contribution_count": 1,
                "unvetted": False,
            },
        ]
    )
    monkeypatch.setattr(
        repository, "find_experts_for_concept", repo.find_experts_for_concept
    )

    async def fail_llm(**kwargs: Any) -> Any:
        raise AssertionError("external LLM must not be called for an expert answer")

    monkeypatch.setattr("app.shared.llm_client.chat_completion", fail_llm)
    with patch.object(
        service, "retrieve_and_fuse", new=_retrieval("EXPERTISE", _PG_NODE)
    ):
        result = await service.process_query_agent_pipeline(
            "Who knows most about PostgreSQL?", query_type="EXPERTISE"
        )

    formatted = result["formatted_output"]
    answer = str(formatted["answer"])
    assert answer != ZERO_EVIDENCE_MESSAGE
    assert "Priya Sharma" in answer
    assert "Arjun Mehta" in answer
    assert "90" in answer
    assert "40" in answer
    assert answer.index("Priya Sharma") < answer.index("Arjun Mehta")
    ids = [c["source_id"] for c in formatted["citations"]]
    assert [i for i in ids if i.startswith("entity:")] == [
        "entity:Priya Sharma",
        "entity:Arjun Mehta",
    ]
    assert repo.calls == ["PostgreSQL"]


async def test_expert_concept_keeps_multiple_words_and_casing() -> None:
    assert _expert_concept("Who knows most about PostgreSQL?") == "PostgreSQL"
    assert _expert_concept("who knows MOST about google oauth?") == "google oauth"
    assert (
        _expert_concept("Who knows most about deployment pipeline?")
        == "deployment pipeline"
    )
    assert _expert_concept("Who knows about MongoDB?") == "MongoDB"


async def test_multi_word_concept_uses_full_phrase(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo(
        [
            {
                "entity_name": "Priya Sharma",
                "contribution_score": 60.0,
                "contribution_count": 2,
                "unvetted": False,
            }
        ]
    )

    async def no_driver(concept_name: str, driver: Any) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(
        "app.agents.graph_traversal_specialist._experts_from_neo4j", no_driver
    )
    result = await _traverse_expertise(
        "who knows most about google oauth?", repository=repo
    )

    assert repo.calls == ["google oauth"]
    assert len(result["expert_results"]) == 1
    assert "Priya Sharma" in result["answer"]


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows

    async def single(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _Session:
    def __init__(self, results: list[list[dict[str, Any]]]) -> None:
        self._results = list(results)
        self.queries: list[str] = []

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, query: str, **kwargs: Any) -> _Rows:
        self.queries.append(query)
        return _Rows(self._results.pop(0) if self._results else [])


class _Driver:
    def __init__(self, results: list[list[dict[str, Any]]]) -> None:
        self.session_obj = _Session(results)

    def session(self) -> _Session:
        return self.session_obj


async def test_repository_matches_concept_case_insensitively_with_marker() -> None:
    driver = _Driver(
        [
            [{"exists": 1}],
            [
                {
                    "entity_name": "Priya Sharma",
                    "contribution_score": 90.0,
                    "contribution_count": 3,
                    "unvetted": 1,
                }
            ],
        ]
    )

    rows = await list_experts_for_concept("postgresql", driver=driver)  # type: ignore[arg-type]

    assert rows and rows[0]["unvetted"] == 1
    assert "toLower(c.name) = toLower($name)" in driver.session_obj.queries[0]
    assert "toLower(c.name) = toLower($name)" in driver.session_obj.queries[1]
    assert "unvetted" in driver.session_obj.queries[1]


async def test_aliased_or_merged_person_appears_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo(
        [
            {
                "entity_name": "Priya Sharma",
                "contribution_score": 90.0,
                "contribution_count": 2,
                "unvetted": False,
            },
            {
                "entity_name": "Priya Sharma",
                "contribution_score": 30.0,
                "contribution_count": 1,
                "unvetted": False,
            },
        ]
    )

    async def no_driver(concept_name: str, driver: Any) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(
        "app.agents.graph_traversal_specialist._experts_from_neo4j", no_driver
    )
    result = await _traverse_expertise(
        "Who knows most about PostgreSQL?", repository=repo
    )

    experts = result["expert_results"]
    assert len(experts) == 1
    assert experts[0]["properties"]["contribution_score"] == 120.0
    assert result["answer"].count("Priya Sharma") == 1


async def test_unknown_concept_gives_clear_abstention(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo([])
    monkeypatch.setattr(
        repository, "find_experts_for_concept", repo.find_experts_for_concept
    )

    async def no_driver(concept_name: str, driver: Any) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(
        "app.agents.graph_traversal_specialist._experts_from_neo4j", no_driver
    )

    async def fail_llm(**kwargs: Any) -> Any:
        raise AssertionError("external LLM must not be called for an abstention")

    monkeypatch.setattr("app.shared.llm_client.chat_completion", fail_llm)
    with patch.object(
        service, "retrieve_and_fuse", new=_retrieval("EXPERTISE", _PG_NODE)
    ):
        result = await service.process_query_agent_pipeline(
            "Who knows most about Kubernetes?", query_type="EXPERTISE"
        )

    formatted = result["formatted_output"]
    assert formatted["answer"] == ZERO_EVIDENCE_MESSAGE
    assert formatted["citations"] == []
    assert formatted["confidence"] == 0.0


async def test_unvetted_expert_evidence_is_blocked_from_external_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _Repo(
        [
            {
                "entity_name": "Secret Person",
                "contribution_score": 90.0,
                "contribution_count": 1,
                "unvetted": True,
            }
        ]
    )

    async def no_driver(concept_name: str, driver: Any) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(
        "app.agents.graph_traversal_specialist._experts_from_neo4j", no_driver
    )
    result = await _traverse_expertise(
        "Who knows most about PostgreSQL?", repository=repo
    )
    evidence = result["expert_results"]

    assert evidence[0]["properties"]["unvetted"] is True
    assert await filter_to_llm(evidence) == []

    settings = SimpleNamespace(nvidia_api_key="test-key", nvidia_model_smart="test")
    monkeypatch.setattr(service, "get_settings", lambda: settings)

    async def fail_llm(**kwargs: Any) -> Any:
        raise AssertionError("unvetted name reached the external LLM")

    monkeypatch.setattr("app.shared.llm_client.chat_completion", fail_llm)
    assert (
        await service._llm_answer("Who knows most about PostgreSQL?", evidence) is None
    )
