"""The "All" graph view must return linked, readable, correctly keyed nodes."""

from __future__ import annotations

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
