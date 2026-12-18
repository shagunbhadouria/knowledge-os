"""The "All" graph view must return linked, readable, correctly keyed nodes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from app.auth.jwt_service import issue_token_pair
from app.graph import graph_view, repository
from app.testing_support import api_client

ROWS: dict[str, list[dict[str, Any]]] = {
    "Concept": [{"name": "NATS"}],
    "Entity": [{"canonical_name": "arjun"}],
    "Decision": [{"uid": "decision:1", "statement": "Use NATS for billing"}],
    "Source": [{"external_id": "file:abc", "content_preview": "We chose NATS"}],
    "Question": [],
}
RELATIONSHIPS = [
    {"source": "NATS", "target": "file:abc", "type": "MENTIONED_IN"},
    {"source": "arjun", "target": "decision:1", "type": "DECIDED"},
    {"source": "NATS", "target": "not-in-view", "type": "MENTIONED_IN"},
]


async def _list_nodes_by_label(
    label: str, **_: Any
) -> tuple[list[dict[str, Any]], int]:
    return ROWS[label], len(ROWS[label])


async def _list_all_relationships() -> list[dict[str, Any]]:
    return RELATIONSHIPS


@pytest.fixture(autouse=True)
def _fake_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repository, "list_nodes_by_label", _list_nodes_by_label)
    monkeypatch.setattr(repository, "list_all_relationships", _list_all_relationships)


@pytest.mark.asyncio
async def test_view_returns_every_type_with_ids_and_names() -> None:
    nodes, total, _ = await graph_view.build_graph_view(50)
    by_id = {node.id: node for node in nodes}
    assert total == 4
    assert by_id["NATS"].type == "Concept"
    assert by_id["decision:1"].properties["name"] == "Use NATS for billing"
    assert by_id["decision:1"].properties["key_property"] == "uid"
    assert by_id["file:abc"].properties["name"] == "We chose NATS"
    assert by_id["file:abc"].properties["key_property"] == "external_id"


@pytest.mark.asyncio
async def test_view_keeps_only_links_between_returned_nodes() -> None:
    _, _, links = await graph_view.build_graph_view(50)
    assert links == RELATIONSHIPS[:2]


def test_node_without_any_id_is_skipped() -> None:
    assert graph_view.to_view_node("Source", {"content_preview": "orphan"}) is None


@pytest.fixture
async def _auth_headers(_fake_redis: None) -> dict[str, str]:
    pair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


async def test_route_type_all_returns_nodes_and_links(
    _auth_headers: dict[str, str],
) -> None:
    async with api_client() as client:
        response = await client.get(
            "/api/v1/graph/nodes", params={"type": "All"}, headers=_auth_headers
        )

    data = response.json()["data"]
    assert response.status_code == 200
    assert {n["id"] for n in data["nodes"]} == {
        "NATS",
        "arjun",
        "decision:1",
        "file:abc",
    }
    assert len(data["links"]) == 2


def _at(day: int) -> datetime:
    return datetime(2026, 1, day, tzinfo=UTC)


def test_node_is_hidden_before_it_starts_and_after_it_ends() -> None:
    props = {"valid_from": _at(10), "valid_until": _at(20)}
    assert not graph_view.valid_at(props, _at(9))
    assert graph_view.valid_at(props, _at(15))
    assert not graph_view.valid_at(props, _at(20))


def test_open_ended_and_undated_nodes_stay_visible() -> None:
    assert graph_view.valid_at({"valid_from": _at(10)}, _at(30))
    assert graph_view.valid_at({}, _at(1))
    assert graph_view.valid_at({"ingested_at": "2026-01-05T00:00:00Z"}, _at(6))
    assert not graph_view.valid_at({"ingested_at": "2026-01-05T00:00:00Z"}, _at(4))


async def test_time_travel_drops_a_reversed_decision_and_its_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = {k: list(v) for k, v in ROWS.items()}
    rows["Decision"] = [
        {
            "uid": "decision:1",
            "statement": "Use NATS for billing",
            "valid_from": _at(10),
            "valid_until": _at(20),
        }
    ]

    async def by_label(label: str, **_: Any) -> tuple[list[dict[str, Any]], int]:
        return rows[label], len(rows[label])

    monkeypatch.setattr(repository, "list_nodes_by_label", by_label)

    during, _, during_links = await graph_view.build_graph_view(50, _at(15))
    after, _, after_links = await graph_view.build_graph_view(50, _at(25))

    assert "decision:1" in {n.id for n in during}
    assert "decision:1" not in {n.id for n in after}
    assert len(during_links) == 2
    assert len(after_links) == 1
