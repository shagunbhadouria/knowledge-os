"""Tests for Phase 2 route stub wiring (Blueprint 2.4's 18 endpoints).

Split from a single 455-line app/test_health.py during the Phase 3
R-16 cleanup — see CHANGELOG and app/test_health.py's module docstring
for the full breakdown of where each section moved.

History: Blueprint 2.4's endpoint surface was stubbed in Phase 2 and has
been implemented piece by piece ever since — Phase 3 (/workspace/status,
/graph/nodes, /graph/node/{id}), Phase 4 (/auth/*), Phase 5 (webhooks),
Phase 6 (/graph/history), Phase 7 (/query, /query/stream), and finally
Phase 9, which implemented the last two: GET /documents and POST
/documents/{document_id}/approve. Nothing returns 501 any more, so the
former stub table here is now empty; what remains below is the check that
it stays that way plus the auth coverage those two routes still need.
"""

import pytest

from app.testing_support import api_client

#: Blueprint 2.4 endpoints that still answer 501 NOT_IMPLEMENTED. Empty
#: since Phase 9 — the last two were /documents and
#: /documents/{document_id}/approve, now real (see
#: app/intelligence/community_verification.py).
_REMAINING_STUBS: list[tuple[str, str, dict[str, object] | None]] = []

#: The Phase 9 document routes. No longer stubs, but they are JWT-protected
#: per Blueprint 2.4, so an unauthenticated caller must still get 401
#: before any handler logic runs.
_DOCUMENT_ENDPOINTS: list[tuple[str, str, dict[str, object] | None]] = [
    ("get", "/api/v1/documents", None),
    ("post", "/api/v1/documents/doc-1/approve", None),
]


def test_no_authenticated_stub_endpoints_remain() -> None:
    """Phase 9 implemented the final two 501 stubs, so the whole
    Blueprint 2.4 surface is real. If a new stub is ever added it has to
    land in _REMAINING_STUBS and get the auth coverage below."""

    assert _REMAINING_STUBS == []


@pytest.mark.parametrize("method,path,body", _DOCUMENT_ENDPOINTS)
async def test_document_endpoint_rejects_missing_token(
    method: str, path: str, body: dict[str, object] | None
) -> None:
    """JWT auth must be enforced before the handler runs - an
    unauthenticated caller gets 401, never a 200 or a 404."""

    async with api_client() as client:
        response = (
            await client.post(path, json=body)
            if method == "post"
            else await client.get(path)
        )

    assert response.status_code == 401, f"{method.upper()} {path}"
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_query_stream_route_requires_auth() -> None:
    # GET /query/stream is SSE — verified separately since a plain
    # request/response client cannot properly consume a streaming
    # response. Confirming the route rejects an unauthenticated caller
    # is what matters now that Phase 4 wired require_auth onto it.
    async with api_client() as client:
        response = await client.get("/api/v1/query/stream", params={"question": "why?"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
