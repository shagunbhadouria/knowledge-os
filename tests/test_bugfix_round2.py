"""Regression tests for the second bug-fix round (written before fixes)."""

from __future__ import annotations

import asyncio
import subprocess
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from app.graph import repository, routes_detail
from app.graph import routes as graph_routes
from app.intelligence import community_verification
from app.shared.errors import UnauthorizedError
from app.shared.schemas import (
    DriftResponse,
    Gap,
    GeneratedDocument,
    GraphHistoryResponse,
    GraphNode,
    WorkspaceStatusResponse,
)

from scripts import eval_rag
from tests.data.eval_queries import EvalQuery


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


def _request() -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(request_id="req-1"))


def _response() -> SimpleNamespace:
    return SimpleNamespace()


def test_smart_model_default_uses_lightning_everywhere() -> None:
    root = Path(__file__).resolve().parents[1]
    old = "nvidia/nemotron-3-" + "ultra-550b-a55b"
    new = "nvidia/nemotron-3.5-lightning-30b-a3b"
    tracked = subprocess.check_output(
        ["git", "ls-files"], cwd=root, text=True
    ).splitlines()
    offenders: list[str] = []
    for rel in tracked:
        if rel == ".env" or rel.startswith(".env."):
            if rel != ".env.example":
                continue
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if old in text:
            offenders.append(rel)

    assert offenders == []
    for rel in (".env.example", "docker-compose.yml"):
        assert new in (root / rel).read_text(encoding="utf-8")


async def test_document_and_approval_timestamps_carry_offset() -> None:
    doc = community_verification._document_out(
        {
            "_id": "doc-1",
            "doc_type": "knowledge_transfer",
            "trust_tier": "community_verified",
            "approvals_received": 2,
            "verified_at": datetime(2026, 12, 29, 10, 0, 0),
        }
    )
    assert doc.model_dump(mode="json")["verified_at"].endswith(("+00:00", "Z"))

    legacy = community_verification._document_out(
        {
            "_id": "doc-2",
            "doc_type": "knowledge_transfer",
            "trust_tier": "community_verified",
            "approvals_received": 2,
            "verified_at": "2026-12-29T10:00:00",
        }
    )
    assert legacy.model_dump(mode="json")["verified_at"].endswith(("+00:00", "Z"))

    with patch.object(
        community_verification,
        "find_user_name_by_google_sub",
        new=AsyncMock(return_value="Priya Sharma"),
    ):
        approval = await community_verification._approval_out(
            {"user_id": "u1", "approved_at": "2026-12-29T10:00:00"}
        )
    assert approval.model_dump(mode="json")["approved_at"].endswith(("+00:00", "Z"))

    assert (
        GeneratedDocument(
            id="d",
            doc_type="knowledge_transfer",
            trust_tier="community_verified",
            approvals_received=2,
            verified_at="2026-12-29T10:00:00",
        )
        .model_dump(mode="json")["verified_at"]
        .endswith(("+00:00", "Z"))
    )


async def test_workspace_status_and_gaps_timestamps_carry_offset() -> None:
    with (
        patch.object(
            repository,
            "get_node_counts_by_label",
            new=AsyncMock(return_value={}),
        ),
        patch.object(
            repository,
            "get_last_ingested_at",
            new=AsyncMock(return_value=datetime(2026, 12, 29, 10, 0, 0)),
        ),
        patch.object(
            repository,
            "get_unanswered_question_count",
            new=AsyncMock(return_value=0),
        ),
    ):
        response = await graph_routes.workspace_status.__wrapped__(
            _request(), _response(), None
        )
    assert response.data.model_dump(mode="json")["last_ingested_at"].endswith(
        ("+00:00", "Z")
    )

    rows = [
        {
            "text": "When is lunch?",
            "asked_by": "u1",
            "asked_at": "2026-12-29T10:00:00",
            "ask_count": 3,
        }
    ]
    with patch(
        "app.intelligence.gap_detector.list_gaps", new=AsyncMock(return_value=rows)
    ):
        response = await graph_routes.list_gaps.__wrapped__(
            _request(), _response(), None, limit=50
        )
    gap_payload = response.data.model_dump(mode="json")
    assert gap_payload["gaps"][0]["asked_at"].endswith(("+00:00", "Z"))

    assert (
        Gap(text="Q", asked_by="u", asked_at="2026-12-29T10:00:00", ask_count=1)
        .model_dump(mode="json")["asked_at"]
        .endswith(("+00:00", "Z"))
    )
    assert (
        WorkspaceStatusResponse(
            entity_count=1,
            decision_count=0,
            source_count=0,
            gap_count=0,
            last_ingested_at="2026-12-29T10:00:00",
        )
        .model_dump(mode="json")["last_ingested_at"]
        .endswith(("+00:00", "Z"))
    )


def _all_timestamp_fields() -> dict[str, Any]:
    return {
        "valid_from": "2026-12-29T10:00:00",
        "valid_until": "2026-12-30T10:00:00",
        "last_confirmed_at": "2026-12-29T11:00:00",
        "last_active_at": "2026-12-29T12:00:00",
        "decided_at": "2026-12-29T13:00:00",
        "reversed_at": "2026-12-29T14:00:00",
        "ingested_at": "2026-12-29T15:00:00",
        "asserted_at": "2026-12-29T16:00:00",
        "asked_at": "2026-12-29T17:00:00",
        "detected_at": "2026-12-29T18:00:00",
        "generated_at": "2026-12-29T19:00:00",
        "processed_at": "2026-12-29T20:00:00",
        "timestamp": "2026-12-29T21:00:00",
    }


async def test_graph_node_history_and_drift_timestamps_carry_offset() -> None:
    props = _all_timestamp_fields()
    node = GraphNode(id="n1", type="Decision", properties=props)
    node_payload = node.model_dump(mode="json")
    for key in props:
        assert node_payload["properties"][key].endswith(("+00:00", "Z")), key

    history = GraphHistoryResponse(
        node_state_at_timestamp={
            "at": "2026-12-29T10:00:00",
            "nodes": [{"valid_from": "2026-12-29T10:00:00"}],
        },
        changes_since=[{"valid_until": "2026-12-29T10:00:00"}],
    ).model_dump(mode="json")
    assert history["node_state_at_timestamp"]["at"].endswith(("+00:00", "Z"))
    assert history["node_state_at_timestamp"]["nodes"][0]["valid_from"].endswith(
        ("+00:00", "Z")
    )
    assert history["changes_since"][0]["valid_until"].endswith(("+00:00", "Z"))

    drift = DriftResponse(
        drift_detected=True,
        summary="closed",
        changes=[{"valid_from": "2026-12-29T10:00:00"}],
    ).model_dump(mode="json")
    assert drift["changes"][0]["valid_from"].endswith(("+00:00", "Z"))

    with (
        patch(
            "app.graph.temporal_repository.nodes_valid_at",
            new=AsyncMock(return_value=[{"valid_from": "2026-12-29T10:00:00"}]),
        ),
        patch(
            "app.graph.temporal_repository.counts_valid_at",
            new=AsyncMock(return_value={"Concept": 1}),
        ),
        patch(
            "app.graph.temporal_repository.nodes_closed_since",
            new=AsyncMock(return_value=[{"valid_until": "2026-12-29T11:00:00"}]),
        ),
    ):
        response = await routes_detail.node_history.__wrapped__(
            _request(),
            _response(),
            None,
            at=datetime(2026, 12, 29, 10, 0, 0),
            type="Concept",
            limit=50,
        )
    payload = response.data.model_dump(mode="json")
    assert payload["node_state_at_timestamp"]["at"].endswith(("+00:00", "Z"))
    assert payload["node_state_at_timestamp"]["nodes"][0]["valid_from"].endswith(
        ("+00:00", "Z")
    )
    assert payload["changes_since"][0]["valid_until"].endswith(("+00:00", "Z"))


async def _call_top3(
    rows: list[dict[str, Any]],
    claims: SimpleNamespace,
    *,
    stored_name: str = "",
    linked_entity: str = "",
) -> None:
    with (
        patch("app.database.neo4j.get_driver", return_value=_Driver(rows)),
        patch.object(
            community_verification,
            "find_user_name_by_google_sub",
            new=AsyncMock(return_value=stored_name),
        ),
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value=linked_entity),
        ),
    ):
        await community_verification._enforce_top3(
            {"subject_entity_id": "Priya Sharma"}, claims
        )


async def test_approval_rejects_display_name_alone() -> None:
    rows = [{"entity": "Priya Sharma", "aliases": ["ps2024"], "score": 220.0}]
    claims = SimpleNamespace(
        user_id="google-sub-name-only",
        email="stranger@example.com",
        name="Priya Sharma",
    )

    with pytest.raises(UnauthorizedError):
        await _call_top3(rows, claims, stored_name="Priya Sharma", linked_entity="")


async def test_approval_rejects_local_part_alone() -> None:
    rows = [{"entity": "Divya Rao", "aliases": ["divya.rao"], "score": 40.0}]
    claims = SimpleNamespace(
        user_id="google-sub-local",
        email="divya.rao@company.com",
        name="Different Person",
    )

    with pytest.raises(UnauthorizedError):
        await _call_top3(rows, claims, linked_entity="")


async def test_approval_accepts_exact_full_email_alias() -> None:
    rows = [
        {
            "entity": "Divya Rao",
            "aliases": ["divya.rao@company.com"],
            "score": 40.0,
        }
    ]
    claims = SimpleNamespace(
        user_id="google-sub-email",
        email="divya.rao@company.com",
        name="Different Person",
    )

    await _call_top3(rows, claims, linked_entity="")


def test_eval_default_baseline_path_uses_current_date() -> None:
    default_path = eval_rag.default_baseline_path
    path = default_path(date(2026, 12, 29))
    assert path == "docs/EVAL_BASELINE_2026-12-29.md"
    assert path != "docs/EVAL_BASELINE_2026-12-23.md"


async def test_eval_measures_retrieval_and_end_to_end_separately() -> None:
    async def retriever(question: str) -> dict[str, Any]:
        await asyncio.sleep(0.02)
        return {
            "fused_results": [],
            "answer": "answer",
            "guard": {"claims_checked": 0, "claims_rejected": 0},
            "retrieval_latency_ms": 1.5,
        }

    result = await eval_rag._run_one(
        EvalQuery(question="q", group="answerable"), retriever
    )

    assert result.retrieval_latency_ms == 1.5
    assert result.latency_ms >= 15.0
    assert result.latency_ms > result.retrieval_latency_ms


async def test_eval_baseline_reports_retrieval_and_end_to_end_separately(
    tmp_path: Path,
) -> None:
    query = EvalQuery(question="q", group="answerable", expected_node_ids=["a"])
    result = eval_rag.QueryResult(
        query=query,
        retrieved_ids=["a"],
        answer="answer",
        guard_rejected=0,
        guard_total=0,
        latency_ms=1191.0,
        retrieval_latency_ms=132.0,
    )
    report = eval_rag.EvalReport(
        n_answerable=1,
        n_unanswerable=0,
        precision_at_3=0.3333,
        abstention_rate=0.0,
        guard_strip_rate=0.0,
        p95_latency_ms=1191.0,
        p50_latency_ms=1191.0,
        p50_retrieval_latency_ms=132.0,
        p95_retrieval_latency_ms=132.0,
        per_query=[result],
    )
    baseline = tmp_path / "baseline.md"
    eval_rag._write_baseline(report=report, corpus_size=1, baseline_path=str(baseline))
    text = baseline.read_text(encoding="utf-8")

    assert "- **p95 retrieval latency:** 132.0 ms" in text
    assert "- **p95 end-to-end latency:** 1191.0 ms" in text
    assert "- **p50 retrieval latency:** 132.0 ms" in text
    assert "- **p50 end-to-end latency:** 1191.0 ms" in text
