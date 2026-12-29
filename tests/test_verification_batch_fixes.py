"""Regression tests for the Part 1 verification batch fixes (a-f).

Written before each fix and run once failing, then once passing.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.agents.causal_inference_specialist import run as run_causal
from app.ingestion import privacy_classifier
from app.ingestion.privacy_classifier import classify_with_keywords
from app.query.answer import build_answer
from app.retrieval import _log_knowledge_gap
from app.retrieval.confidence_scorer import build_breakdown, score_confidence
from app.shared.constants import ZERO_EVIDENCE_MESSAGE
from app.shared.errors import UnauthorizedError
from app.shared.event_schema import PrivacyLevel
from app.shared.middleware import (
    RequestContextMiddleware,
    install_error_handlers,
)
from app.websearch import fallback
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

_ROOT = Path(__file__).resolve().parent.parent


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


class _CausalRepo:
    def __init__(self, decisions: dict[str, dict[str, Any]]) -> None:
        self._decisions = decisions

    async def get_decision_by_id(self, decision_id: str) -> dict[str, Any] | None:
        return self._decisions.get(decision_id)

    async def get_causal_chain(self, decision_id: str) -> list[dict[str, Any]]:
        return []


def _fused_node(
    node_id: str,
    node_type: str,
    text: str,
    properties: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": node_id,
        "node_type": node_type,
        "text": text,
        "properties": properties,
    }


# ---------------------------------------------------------------------------
# a. Causal answer selection, reason from cited source, later SUPERSEDES
# ---------------------------------------------------------------------------


async def test_causal_lookup_picks_postgresql_decision_not_newer_billing() -> None:
    driver = _Driver(
        [
            {
                "uid": "uid-billing",
                "statement": ("Move billing alerts from email to Slack notifications"),
            },
            {
                "uid": "uid-pg",
                "statement": "Move from PostgreSQL to MongoDB for the events service",
            },
        ]
    )

    from app.agents.causal_inference_specialist import lookup_decision_by_keywords

    found = await lookup_decision_by_keywords(
        "Why did we move away from PostgreSQL?", driver
    )

    assert found == "uid-pg"


async def test_causal_answer_states_schema_flexibility_from_pr_147() -> None:
    pg_statement = "Move from PostgreSQL to MongoDB for the events service"
    source_text = (
        "Switch events service from PostgreSQL to MongoDB for schema flexibility"
    )
    repo = _CausalRepo(
        {
            "uid-pg": {
                "uid": "uid-pg",
                "statement": pg_statement,
                "decided_by": "Priya Sharma",
                "source_url": "https://github.com/shagunbhadouria/knowledge-os/pull/147",
                "status": "active",
                "superseded_by": None,
            }
        }
    )
    driver = _Driver([{"uid": "uid-pg", "statement": pg_statement}])
    fused = [
        _fused_node(
            "decision:uid-pg",
            "Decision",
            pg_statement,
            {
                "statement": pg_statement,
                "decided_by": "Priya Sharma",
                "source_url": "https://github.com/shagunbhadouria/knowledge-os/pull/147",
            },
        ),
        _fused_node(
            "source:seed-pr-147",
            "Source",
            source_text,
            {
                "content_preview": source_text,
                "url": "https://github.com/shagunbhadouria/knowledge-os/pull/147",
            },
        ),
    ]
    state = {
        "query": "Why did we move away from PostgreSQL?",
        "query_type": "CAUSAL",
        "driver": driver,
        "repository": repo,
        "retrieved_context": fused,
    }

    output = await run_causal(state)

    assert output["mode"] == "causal_traversal"
    answer = str(output.get("answer", ""))
    assert "schema flexibility" in answer
    assert "pull/147" in answer

    payload = build_answer(
        fused=fused,
        query_type="CAUSAL",
        agents_used=["coordinator", "CausalInferenceSpecialist"],
        llm_answer=answer,
    )
    assert "schema flexibility" in payload["answer"]
    assert "pull/147" in payload["answer"]
    cited = {c["source_id"] for c in payload["citations"]}
    assert "source:seed-pr-147" in cited


async def test_causal_answer_mentions_later_supersedes_reversal() -> None:
    old_statement = "Use JWT for auth instead of session cookies"
    new_statement = "Require Google OAuth 2.0 for all authentication"
    repo = _CausalRepo(
        {
            "uid-jwt": {
                "uid": "uid-jwt",
                "statement": old_statement,
                "decided_by": "Arjun Mehta",
                "source_url": "https://github.com/shagunbhadouria/knowledge-os/pull/12",
                "status": "superseded",
                "superseded_by": new_statement,
            },
            new_statement: {
                "uid": "uid-oauth",
                "statement": new_statement,
                "decided_by": "Arjun Mehta",
            },
        }
    )
    driver = _Driver([{"uid": "uid-jwt", "statement": old_statement}])
    fused = [
        _fused_node(
            "decision:uid-jwt",
            "Decision",
            old_statement,
            {"statement": old_statement, "decided_by": "Arjun Mehta"},
        ),
        _fused_node(
            "decision:uid-oauth",
            "Decision",
            new_statement,
            {"statement": new_statement, "decided_by": "Arjun Mehta"},
        ),
        _fused_node(
            "source:seed-pr-12",
            "Source",
            "Add JWT middleware to all protected routes",
            {"content_preview": "Add JWT middleware to all protected routes"},
        ),
    ]
    state = {
        "query": "Why did we use JWT for auth?",
        "query_type": "CAUSAL",
        "driver": driver,
        "repository": repo,
        "retrieved_context": fused,
    }

    output = await run_causal(state)

    answer = str(output.get("answer", ""))
    assert "supersed" in answer.lower()
    assert "Google OAuth" in answer


# ---------------------------------------------------------------------------
# b. Blueprint confidence formula
# ---------------------------------------------------------------------------


def test_blueprint_confidence_formula_and_recency_buckets() -> None:
    assert (
        score_confidence(source_count=1, contradiction_count=2, recency_days=10) == 0.42
    )
    assert (
        score_confidence(source_count=1, contradiction_count=0, recency_days=10) == 0.6
    )
    assert (
        score_confidence(
            source_count=2,
            contradiction_count=1,
            recency_days=60,
            verified=True,
        )
        == 0.665
    )
    assert (
        score_confidence(source_count=3, contradiction_count=0, recency_days=400) == 0.5
    )
    assert build_breakdown(source_count=1, recency_days=29)["recency_score"] == 1.0
    assert build_breakdown(source_count=1, recency_days=30)["recency_score"] == 0.85
    assert build_breakdown(source_count=1, recency_days=90)["recency_score"] == 0.70
    assert build_breakdown(source_count=1, recency_days=365)["recency_score"] == 0.50


def test_contradiction_counts_only_agreeing_sources_in_confidence() -> None:
    fused: list[dict[str, Any]] = [
        {
            "id": "concept:payments",
            "text": "payments",
            "properties": {"contradiction_count": 1},
        },
        {"id": "source:a", "text": "we use PostgreSQL for payments"},
        {"id": "source:b", "text": "we use MongoDB for payments"},
    ]
    result = build_answer(
        fused=fused,
        query_type="FACTUAL",
        agents_used=[],
        llm_answer=("we use PostgreSQL for payments. we use MongoDB for payments."),
    )

    assert result["confidence_breakdown"]["source_count"] == 1
    assert result["confidence_breakdown"]["contradiction_penalty"] == 0.15
    assert result["confidence"] == 0.51
    agreed = build_answer(
        fused=[fused[1]],
        query_type="FACTUAL",
        agents_used=[],
        llm_answer="we use PostgreSQL for payments",
    )
    assert result["confidence"] < agreed["confidence"]


# ---------------------------------------------------------------------------
# c. Abstention breakdown and knowledge-gap message/logging
# ---------------------------------------------------------------------------


def test_zero_evidence_breakdown_and_message() -> None:
    result = build_answer(
        fused=[],
        query_type="FACTUAL",
        agents_used=["retrieval-hybrid"],
        llm_answer=None,
    )

    assert result["answer"] == (
        "OmniRAG could not find relevant information for this question in the "
        "current knowledge graph. This question has been logged as a "
        "knowledge gap."
    )
    assert result["answer"] == ZERO_EVIDENCE_MESSAGE
    assert result["confidence"] == 0.0
    assert result["confidence_breakdown"] == {
        "source_count": 0,
        "recency_score": 0.0,
        "contradiction_penalty": 0.0,
        "verification_bonus": 0.0,
    }


async def test_knowledge_gap_is_written_as_question_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.graph import write_repository

    create_question = AsyncMock(return_value="question-uid")
    monkeypatch.setattr(write_repository, "create_question", create_question)

    await _log_knowledge_gap("What is the capital of France?")

    create_question.assert_awaited_once()
    assert create_question.await_args is not None
    kwargs = create_question.await_args.kwargs
    assert kwargs["text"] == "What is the capital of France?"
    assert kwargs["asked_by"] == "system"
    assert kwargs["source_external_id"] == "retrieval-gap"


# ---------------------------------------------------------------------------
# d. Production image bakes the embedding model
# ---------------------------------------------------------------------------


def test_production_dockerfile_bakes_embedding_model() -> None:
    dockerfile = (_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert "FASTEMBED_CACHE_PATH" in dockerfile
    assert "/opt/fastembed_cache" in dockerfile
    assert "HF_HUB_OFFLINE" in dockerfile
    assert "COPY --from=" in dockerfile
    assert "TextEmbedding(" in dockerfile
    assert "EMBEDDING_MODEL_NAME" in dockerfile


# ---------------------------------------------------------------------------
# e. dev_token.py usage text has no Windows path
# ---------------------------------------------------------------------------


def test_dev_token_usage_has_no_windows_path() -> None:
    source = (_ROOT / "scripts" / "dev_token.py").read_text(encoding="utf-8")

    assert "Scripts" not in source
    assert ".venv\\" not in source
    assert ".venv/bin/python scripts/dev_token.py" in source


# ---------------------------------------------------------------------------
# f. Neo4j outage 503 and web fallback privacy gate
# ---------------------------------------------------------------------------


async def test_neo4j_dns_resolution_error_returns_503() -> None:
    probe_app = FastAPI()
    probe_app.add_middleware(RequestContextMiddleware)
    install_error_handlers(probe_app)

    @probe_app.get("/probe/neo4j-down")
    async def _neo4j_down() -> None:
        try:
            raise OSError("name resolution failure")
        except OSError as exc:
            raise ValueError("Cannot resolve address neo4j:7687") from exc

    @probe_app.get("/probe/normal-value-error")
    async def _normal_error() -> None:
        raise ValueError("ordinary bad input")

    @probe_app.get("/probe/unauthorized")
    async def _unauthorized() -> None:
        raise UnauthorizedError("Missing token.")

    transport = ASGITransport(app=probe_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        down = await client.get("/probe/neo4j-down")
        ordinary = await client.get("/probe/normal-value-error")

    assert down.status_code == 503
    envelope = down.json()
    assert envelope["success"] is False
    assert envelope["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert envelope["meta"]["request_id"]
    assert ordinary.status_code == 500
    assert ordinary.json()["error"]["code"] == "INTERNAL_ERROR"


async def test_sensitive_web_fallback_questions_blocked_with_classifier_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _classifier_up(text: str) -> str:
        return json.dumps({"privacy_level": "internal_knowledge"})

    monkeypatch.setattr(privacy_classifier, "_ask_ollama", _classifier_up)

    sensitive = [
        "What is Priya Sharma's email address?",
        "What is the phone number for billing support 555-123-4567?",
        "Contact priya@example.com about the billing service",
        "What did Arjun Mehta decide about deployment?",
    ]
    for question in sensitive:
        assert await fallback._privacy_allows_search(question) is False, question

    assert await fallback._privacy_allows_search(
        "What is the boiling point of tungsten?"
    )


def test_keyword_classifier_catches_email_and_phone() -> None:
    assert (
        classify_with_keywords("Contact priya@example.com about billing")
        is PrivacyLevel.SENSITIVE_PERSONAL
    )
    assert (
        classify_with_keywords("Call billing support at 555-123-4567")
        is PrivacyLevel.SENSITIVE_PERSONAL
    )
