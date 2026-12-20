"""Tests for the Phase 3 real routes: /workspace/status, /graph/nodes,
/graph/node/{id}.

Split from a single 455-line app/test_health.py during the Phase 3
R-16 cleanup — see CHANGELOG and app/test_health.py's module docstring
for the full breakdown of where each section moved. Repository calls
are mocked here (no live Neo4j in this unit-test process) — the
real-service proof is tests/test_phase3_integration_seed_and_graph.py.

Phase 4: these routes are now JWT-protected (require_auth), so every
call site below sends a valid Authorization header - added when Phase
4 wired auth onto routes that predate it. Auth is enforced before
input validation runs (an unauthenticated caller must get 401 before
reaching any route-specific logic, not after), so
test_list_nodes_requires_the_type_query_parameter now also needs a
valid token to actually exercise the 400 VALIDATION_ERROR path it
claims to test - without one it would get 401 first and the test would
silently stop testing what its name says it tests.

CR-03 envelope retrofit (this session): every success payload below is
now nested under body["data"] (user confirmed Option B). Error
responses (401, 400, 404) were already enveloped before this session
and are unaffected.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.auth.jwt_service import TokenPair, issue_token_pair
from app.graph import repository
from app.testing_support import api_client


@pytest.fixture
async def _auth_headers(_fake_redis: None) -> dict[str, str]:
    pair: TokenPair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


async def test_workspace_status_calls_repository_and_shapes_the_response(
    _auth_headers: dict[str, str],
) -> None:
    with (
        patch.object(
            repository,
            "get_node_counts_by_label",
            new=AsyncMock(
                return_value={"Entity": 3, "Decision": 2, "Source": 5, "Concept": 3}
            ),
        ),
        patch.object(
            repository,
            "get_last_ingested_at",
            new=AsyncMock(return_value=datetime(2025, 7, 1, tzinfo=UTC)),
        ),
        patch.object(
            repository, "get_unanswered_question_count", new=AsyncMock(return_value=2)
        ),
    ):
        async with api_client() as client:
            response = await client.get(
                "/api/v1/workspace/status", headers=_auth_headers
            )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["entity_count"] == 3
    assert body["decision_count"] == 2
    assert body["source_count"] == 5
    assert body["gap_count"] == 2
    assert body["last_ingested_at"] == "2025-07-01T00:00:00+00:00"


async def test_workspace_status_reports_null_last_ingested_when_graph_is_empty(
    _auth_headers: dict[str, str],
) -> None:
    with (
        patch.object(
            repository,
            "get_node_counts_by_label",
            new=AsyncMock(return_value={}),
        ),
        patch.object(
            repository, "get_last_ingested_at", new=AsyncMock(return_value=None)
        ),
        patch.object(
            repository, "get_unanswered_question_count", new=AsyncMock(return_value=0)
        ),
    ):
        async with api_client() as client:
            response = await client.get(
                "/api/v1/workspace/status", headers=_auth_headers
            )

    assert response.status_code == 200
    assert response.json()["data"]["last_ingested_at"] is None


async def test_workspace_status_requires_auth() -> None:
    async with api_client() as client:
        response = await client.get("/api/v1/workspace/status")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_list_nodes_requires_the_type_query_parameter(
    _auth_headers: dict[str, str],
) -> None:
    # Blueprint 2.4 locks ?type=Concept as required - omitting it must
    # be a 400 VALIDATION_ERROR, not a 500 or a silently-empty list.
    # Requires a valid token so the request actually reaches
    # validation instead of failing auth first.
    async with api_client() as client:
        response = await client.get("/api/v1/graph/nodes", headers=_auth_headers)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_list_nodes_returns_nodes_and_total_for_a_valid_type(
    _auth_headers: dict[str, str],
) -> None:
    with (
        patch.object(
            repository,
            "list_nodes_by_label",
            new=AsyncMock(return_value=([{"name": "PostgreSQL"}], 1)),
        ),
        patch.object(
            repository, "list_all_relationships", new=AsyncMock(return_value=[])
        ),
    ):
        async with api_client() as client:
            response = await client.get(
                "/api/v1/graph/nodes",
                params={"type": "Concept"},
                headers=_auth_headers,
            )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["total"] == 1
    assert body["nodes"][0]["type"] == "Concept"
    assert body["nodes"][0]["properties"] == {"name": "PostgreSQL"}


async def test_list_nodes_returns_links_between_the_returned_nodes(
    _auth_headers: dict[str, str],
) -> None:
    link = {"source": "PostgreSQL", "target": "MongoDB", "type": "RELATED_TO"}
    with (
        patch.object(
            repository,
            "list_nodes_by_label",
            new=AsyncMock(
                return_value=([{"name": "PostgreSQL"}, {"name": "MongoDB"}], 2)
            ),
        ),
        patch.object(
            repository, "list_all_relationships", new=AsyncMock(return_value=[link])
        ),
    ):
        async with api_client() as client:
            response = await client.get(
                "/api/v1/graph/nodes",
                params={"type": "Concept"},
                headers=_auth_headers,
            )

    assert response.status_code == 200
    assert response.json()["data"]["links"] == [link]


async def test_get_node_returns_404_when_repository_finds_nothing(
    _auth_headers: dict[str, str],
) -> None:
    with patch.object(
        repository, "get_node_by_label_and_key", new=AsyncMock(return_value=None)
    ):
        async with api_client() as client:
            response = await client.get(
                "/api/v1/graph/node/DoesNotExist",
                params={"type": "Concept"},
                headers=_auth_headers,
            )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_ktd_trigger_returns_generated_count(
    _auth_headers: dict[str, str],
) -> None:
    with (
        patch("app.database.neo4j.get_driver", return_value=object()),
        patch(
            "app.intelligence.ktd_generator.trigger_ktd_manual",
            new=AsyncMock(return_value=2),
        ),
    ):
        async with api_client() as client:
            response = await client.post("/api/v1/ktd/trigger", headers=_auth_headers)

    assert response.status_code == 200
    assert response.json()["data"]["generated_count"] == 2


async def test_get_node_returns_node_detail_when_found(
    _auth_headers: dict[str, str],
) -> None:
    """Phase 2: relationships, sources and confidence_breakdown are real.

    All three used to be returned empty on every call, so this test
    asserted emptiness. It now asserts the exact graph facts the
    repository reports come back on the wire.
    """

    relationships = [
        {
            "type": "MENTIONED_IN",
            "direction": "outgoing",
            "node_type": "Source",
            "node_id": "gh-commit-1",
        }
    ]
    support = {
        "source_ids": ["gh-commit-1"],
        "latest_source_ingested_at": datetime.now(UTC) - timedelta(days=10),
        "contradiction_count": 1,
    }
    with (
        patch.object(
            repository,
            "get_node_by_label_and_key",
            new=AsyncMock(return_value={"name": "PostgreSQL", "confidence_score": 0.9}),
        ),
        patch.object(
            repository,
            "get_node_relationships",
            new=AsyncMock(return_value=relationships),
        ),
        patch.object(
            repository, "get_node_support_facts", new=AsyncMock(return_value=support)
        ),
    ):
        async with api_client() as client:
            response = await client.get(
                "/api/v1/graph/node/PostgreSQL",
                params={"type": "Concept"},
                headers=_auth_headers,
            )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["node"]["properties"]["name"] == "PostgreSQL"
    assert body["relationships"] == relationships
    assert body["sources"] == ["gh-commit-1"]
    assert body["confidence_breakdown"] == {
        "source_count": 1,
        "recency_score": 0.973,
        "contradiction_penalty": 0.15,
        "verification_bonus": 0.0,
    }
