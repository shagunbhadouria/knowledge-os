"""Tests for Phase 2 route stub wiring (Blueprint 2.4's 18 endpoints).

Split from a single 455-line app/test_health.py during the Phase 3
R-16 cleanup — see CHANGELOG and app/test_health.py's module docstring
for the full breakdown of where each section moved.
"""

import pytest

from app.auth.jwt_service import issue_token_pair
from app.testing_support import api_client

# (method, path, json_body) for the remaining stub endpoints (Blueprint
# 2.4) that require NO auth at all. /health is excluded (real Phase 2
# behavior). GET /workspace/status, GET /graph/nodes, and
# GET /graph/node/{id} are excluded as of Phase 3 -- they now call real
# Neo4j queries (see app/test_graph_routes_phase3.py) and are no longer
# 501 stubs. POST /auth/google and POST /auth/refresh are excluded as
# of Phase 4 -- real Authlib/JWT implementation (see
# app/auth/test_auth.py), no longer 501 stubs.
#
# As of Phase 5 the two webhook routes are real too (HMAC / signing
# secret verified, see app/ingestion/test_ingestion.py), so no stub
# endpoint without auth remains. Every still-a-501-stub route requires
# JWT and lives in _AUTHENTICATED_STUB_ENDPOINTS below.
#
# GET /graph/history left this list in Phase 6: temporal validity
# windows now exist, so it is implemented (app/graph/test_temporal_history.py
# covers both its 401 and its 200 path).

# (method, path, json_body) for stub endpoints that are JWT-protected
# as of Phase 4 - an unauthenticated caller must get 401 before ever
# reaching the "not implemented yet" logic (Blueprint 2.4 marks every
# one of these Auth: JWT).
_AUTHENTICATED_STUB_ENDPOINTS: list[tuple[str, str, dict[str, object] | None]] = [
    ("post", "/api/v1/query", {"question": "why?"}),
    ("get", "/api/v1/graph/drift/postgresql", None),
    ("get", "/api/v1/experts/authentication", None),
    ("get", "/api/v1/gaps", None),
    ("get", "/api/v1/documents", None),
    ("post", "/api/v1/documents/doc-1/approve", None),
]


@pytest.mark.parametrize("method,path,body", _AUTHENTICATED_STUB_ENDPOINTS)
async def test_authenticated_stub_endpoint_rejects_missing_token(
    method: str, path: str, body: dict[str, object] | None
) -> None:
    """JWT auth must be enforced before the "not implemented" logic
    runs - an unauthenticated caller gets 401, never 501."""

    async with api_client() as client:
        response = (
            await client.post(path, json=body)
            if method == "post"
            else await client.get(path)
        )

    assert response.status_code == 401, f"{method.upper()} {path}"
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


@pytest.mark.parametrize("method,path,body", _AUTHENTICATED_STUB_ENDPOINTS)
async def test_authenticated_stub_endpoint_returns_501_with_valid_token(
    method: str, path: str, body: dict[str, object] | None, _fake_redis: None
) -> None:
    pair = await issue_token_pair("user-1", "default", "a@b.com")
    headers = {"Authorization": f"Bearer {pair.access_token}"}

    async with api_client() as client:
        response = (
            await client.post(path, json=body, headers=headers)
            if method == "post"
            else await client.get(path, headers=headers)
        )

    assert response.status_code == 501, f"{method.upper()} {path}"
    assert response.json()["error"]["code"] == "NOT_IMPLEMENTED"


def test_all_18_endpoints_are_accounted_for() -> None:
    # +1 for /health, +1 for /query/stream (SSE, tested separately --
    # a plain client does not stream, see test below), +3 for the
    # routes Phase 3 made real (workspace/status, graph/nodes,
    # graph/node/{id}, tested in app/test_graph_routes_phase3.py),
    # +2 for the routes Phase 4 made real (auth/google, auth/refresh,
    # tested in app/auth/test_auth.py), +4 for the routes Phase 5 made
    # real (ingest/github/webhook, ingest/slack/webhook, ingest/files,
    # ingest/status/{id}, tested in app/ingestion/test_ingestion.py),
    # +1 for the route Phase 6 made real (graph/history, tested in
    # app/graph/test_temporal_history.py).
    assert len(_AUTHENTICATED_STUB_ENDPOINTS) + 2 + 3 + 2 + 4 + 1 == 18


async def test_query_stream_route_requires_auth() -> None:
    # GET /query/stream is SSE — verified separately since a plain
    # request/response client cannot properly consume a streaming
    # response. Confirming the route rejects an unauthenticated caller
    # is what matters now that Phase 4 wired require_auth onto it.
    async with api_client() as client:
        response = await client.get("/api/v1/query/stream", params={"question": "why?"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_query_stream_route_returns_501_with_valid_token(
    _fake_redis: None,
) -> None:
    pair = await issue_token_pair("user-1", "default", "a@b.com")

    async with api_client() as client:
        response = await client.get(
            "/api/v1/query/stream",
            params={"question": "why?"},
            headers={"Authorization": f"Bearer {pair.access_token}"},
        )

    assert response.status_code == 501
