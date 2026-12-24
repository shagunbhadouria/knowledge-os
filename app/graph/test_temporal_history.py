"""GET /graph/history: the temporal read path (Phase 6).

The Neo4j query itself is proven against a real database in
tests/test_phase6_integration_graph.py; here the repository is mocked so the
route's contract (auth, validation, response shape) is pinned without a
database. Kept out of app/test_route_stubs.py because that file is about
routes that are still 501 stubs and this one is no longer one.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.auth.jwt_service import issue_token_pair
from app.graph import temporal_repository
from app.testing_support import api_client

_AT = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


async def _headers() -> dict[str, str]:
    pair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


async def test_history_requires_auth() -> None:
    async with api_client() as client:
        response = await client.get(
            "/api/v1/graph/history", params={"at": _AT.isoformat()}
        )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_history_rejects_an_unknown_label(
    _fake_redis: None,
) -> None:
    # The project's validation handler answers 400 (not FastAPI's default
    # 422); the label is a Literal so an unknown one never reaches Cypher.
    async with api_client() as client:
        response = await client.get(
            "/api/v1/graph/history",
            params={"at": _AT.isoformat(), "type": "NotANode"},
            headers=await _headers(),
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_history_requires_a_timestamp(
    _fake_redis: None,
) -> None:
    async with api_client() as client:
        response = await client.get("/api/v1/graph/history", headers=await _headers())

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_nodes_valid_at_reports_status_at_timestamp() -> None:
    """A node superseded now must report active status when valid at T."""

    class _Rows:
        async def data(self) -> list[dict[str, Any]]:
            return [
                {
                    "n": {
                        "statement": "use PostgreSQL",
                        "status": "superseded",
                        "valid_from": "2026-01-01T00:00:00+00:00",
                        "valid_until": "2026-02-01T00:00:00+00:00",
                    }
                }
            ]

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *args: Any) -> bool:
            return False

        async def run(self, *args: Any, **kwargs: Any) -> _Rows:
            return _Rows()

    class _Driver:
        def session(self) -> _Session:
            return _Session()

    from app.graph import temporal_repository

    nodes = await temporal_repository.nodes_valid_at(
        "Decision", _AT, driver=cast(Any, _Driver())
    )

    assert nodes[0]["status"] == "active"


async def test_history_returns_state_and_changes(
    monkeypatch: pytest.MonkeyPatch,
    _fake_redis: None,
) -> None:
    async def nodes_valid_at(
        label: str, timestamp: datetime, **_: Any
    ) -> list[dict[str, Any]]:
        assert label == "Decision"
        assert timestamp == _AT
        return [{"statement": "use PostgreSQL", "valid_until": None}]

    async def counts_valid_at(timestamp: datetime, **_: Any) -> dict[str, int]:
        return {"Decision": 1}

    async def nodes_closed_since(
        label: str, timestamp: datetime, **_: Any
    ) -> list[dict[str, Any]]:
        return [
            {"statement": "use MongoDB", "valid_until": "2026-02-01T00:00:00+00:00"}
        ]

    monkeypatch.setattr(temporal_repository, "nodes_valid_at", nodes_valid_at)
    monkeypatch.setattr(temporal_repository, "counts_valid_at", counts_valid_at)
    monkeypatch.setattr(temporal_repository, "nodes_closed_since", nodes_closed_since)

    async with api_client() as client:
        response = await client.get(
            "/api/v1/graph/history",
            params={"at": _AT.isoformat(), "type": "Decision"},
            headers=await _headers(),
        )

    assert response.status_code == 200
    data = response.json()["data"]
    state = data["node_state_at_timestamp"]
    assert state["label"] == "Decision"
    assert state["counts"] == {"Decision": 1}
    assert state["nodes"][0]["statement"] == "use PostgreSQL"
    assert data["changes_since"][0]["statement"] == "use MongoDB"
