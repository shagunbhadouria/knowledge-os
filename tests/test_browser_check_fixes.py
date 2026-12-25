"""Regression tests for the manual browser-check defects."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

from app.database import neo4j
from app.database.seeds.ktd_docs import seed_ktd_documents
from app.intelligence import community_verification
from app.intelligence.ktd_template import _generate_ktd_content
from bson import ObjectId

from scripts.eval_corpus import live_node_counts

_ROOT = Path(__file__).resolve().parents[1]


class _FindCollection:
    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        if query.get("_id") == self.doc.get("_id"):
            return dict(self.doc)
        return None


class _InsertCollection:
    def __init__(self) -> None:
        self.inserted: list[dict[str, Any]] = []

    async def count_documents(self, query: dict[str, Any]) -> int:
        del query
        return 0

    async def insert_one(self, doc: dict[str, Any]) -> Any:
        self.inserted.append(dict(doc))
        return SimpleNamespace(inserted_id=ObjectId())


class _Result:
    def __init__(self, payload: Any) -> None:
        self.payload = payload

    async def single(self) -> Any:
        return self.payload

    async def data(self) -> Any:
        return self.payload


class _FakeSession:
    def __init__(self, state: dict[str, Any]) -> None:
        self.state = state

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *args: Any) -> None:
        del args

    async def run(self, query: str, **kwargs: Any) -> _Result:
        if "RETURN 1 AS ok" in query:
            return _Result({"ok": 1})
        if query.startswith("MATCH (k:Keepalive"):
            return _Result({"day": self.state.get("day")})
        if query.startswith("MERGE (k:Keepalive"):
            self.state["write_attempts"] += 1
            if self.state.get("fail_write"):
                raise RuntimeError("write failed")
            self.state["day"] = kwargs["day"]
            return _Result({"day": self.state["day"]})
        return _Result({"label": "Keepalive", "count": 1})


class _FakeDriver:
    def __init__(
        self,
        *,
        fail_write: bool = False,
        count_rows: list[dict[str, Any]] | None = None,
    ) -> None:
        self.state: dict[str, Any] = {
            "day": None,
            "write_attempts": 0,
            "fail_write": fail_write,
        }
        self.count_rows = count_rows or []

    def session(self) -> _FakeSession:
        return _FakeSession(self.state)


class _CountSession:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    async def __aenter__(self) -> _CountSession:
        return self

    async def __aexit__(self, *args: Any) -> None:
        del args

    async def run(self, query: str) -> _Result:
        del query
        return _Result(self.rows)


class _CountDriver:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def session(self) -> _CountSession:
        return _CountSession(self.rows)


def _request() -> Any:
    return SimpleNamespace(state=SimpleNamespace(request_id="req-1"))


def _claims() -> Any:
    return SimpleNamespace(user_id="viewer-1", name="Viewer", email="v@example.com")


async def test_get_document_legacy_approvals_count_matches_list() -> None:
    doc_id = ObjectId()
    approved_at = "2026-01-02T03:04:05+00:00"
    doc = {
        "_id": doc_id,
        "doc_type": "knowledge_transfer",
        "subject_entity_id": "Priya Sharma",
        "content": "A real document body.",
        "trust_tier": "ai_draft",
        "verification_requests": [],
        "approvals": [
            {
                "user_id": "u1",
                "approver_name": "Arjun Mehta",
                "approved_at": approved_at,
            }
        ],
        "approvals_required": 2,
        "approvals_received": 1,
        "verified_at": None,
    }
    collection = _FindCollection(doc)

    with patch.object(
        community_verification,
        "get_generated_documents_collection",
        return_value=collection,
    ):
        route = community_verification.get_document.__wrapped__
        response = await route(_request(), SimpleNamespace(), _claims(), str(doc_id))

    approvals = response.data.approvals
    assert len(approvals) == 1
    assert response.data.document.approvals_received == len(approvals)
    assert approvals[0].approver_name == "Arjun Mehta"


async def test_seed_ktd_documents_have_real_body_and_consistent_approvals() -> None:
    collection = _InsertCollection()
    with patch(
        "app.database.mongodb.get_generated_documents_collection",
        return_value=collection,
    ):
        await seed_ktd_documents()

    priya = collection.inserted[0]
    content = str(priya["content"])
    assert content != "KTD"
    assert "Priya Sharma" in content
    assert "Freebuff" not in content
    assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", content) is None
    assert "2026" in content
    assert priya["approvals_received"] == len(priya["verification_requests"]) == 1


async def test_ktd_template_uses_reader_dates_and_no_tool_name() -> None:
    content = await _generate_ktd_content(
        "Priya Sharma",
        datetime(2026, 6, 15, 12, 0, tzinfo=UTC),
        concepts=["PostgreSQL"],
        decisions=["Move from PostgreSQL to MongoDB"],
    )

    assert "Auto-generated by Freebuff" not in content
    assert "2026-06-15T" not in content
    assert "June 15, 2026" in content
    assert "Generated at:" in content


async def test_keepalive_write_runs_at_most_once_per_day() -> None:
    driver = _FakeDriver()
    first = await neo4j.run_keepalive_write(
        driver=cast(Any, driver), day=date(2026, 12, 25)
    )
    second = await neo4j.run_keepalive_write(
        driver=cast(Any, driver), day=date(2026, 12, 25)
    )
    third = await neo4j.run_keepalive_write(
        driver=cast(Any, driver), day=date(2026, 12, 26)
    )

    assert first is True
    assert second is True
    assert third is True
    assert driver.state["write_attempts"] == 2
    assert driver.state["day"] == "2026-12-26"


async def test_keepalive_write_failure_does_not_mark_neo4j_unhealthy() -> None:
    driver = _FakeDriver(fail_write=True)
    with patch.object(neo4j, "get_driver", return_value=cast(Any, driver)):
        healthy = await neo4j.verify_connectivity()

    assert healthy is True
    assert driver.state["write_attempts"] == 1


async def test_eval_live_counts_exclude_keepalive_node() -> None:
    driver = _CountDriver(
        [{"label": "Concept", "count": 2}, {"label": "Keepalive", "count": 1}]
    )
    counts = await live_node_counts(cast(Any, driver))

    assert counts == {"Concept": 2}


async def test_keepalive_workflow_runs_daily_and_calls_health() -> None:
    workflow = (_ROOT / ".github/workflows/keepalive.yml").read_text()
    assert 'cron: "0 6 * * *"' in workflow
    assert "/api/v1/health" in workflow
