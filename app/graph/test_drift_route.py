"""Tests for GET /graph/drift/{concept} query params and errors — Phase 2.

Blueprint 2.4 names the params `from` and `to`. The route read
`earlier`/`later` instead, and it raised raw HTTPException, so its
errors did not use the standard envelope.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.auth.jwt_service import TokenPair, issue_token_pair
from app.graph import temporal_repository
from app.testing_support import api_client

_DRIFT = "/api/v1/graph/drift/PostgreSQL"
_INTERVAL = {"from": "2025-01-01T00:00:00", "to": "2025-06-01T00:00:00"}


@pytest.fixture
async def _auth_headers(_fake_redis: None) -> dict[str, str]:
    pair: TokenPair = await issue_token_pair("user-1", "default", "a@b.com")
    return {"Authorization": f"Bearer {pair.access_token}"}


async def test_drift_accepts_from_and_to(_auth_headers: dict[str, str]) -> None:
    drift = AsyncMock(return_value={"changes": [], "older_valid": []})
    with patch.object(temporal_repository, "drift_at_timestamp", new=drift):
        async with api_client() as client:
            response = await client.get(_DRIFT, params=_INTERVAL, headers=_auth_headers)

    call = drift.await_args
    assert call is not None
    assert response.status_code == 200
    assert response.json()["data"]["summary"] == "no changes"
    earlier, later = call.args[1:3]
    assert earlier == datetime.fromisoformat("2025-01-01T00:00:00")
    assert later == datetime.fromisoformat("2025-06-01T00:00:00")


async def test_drift_rejects_the_old_earlier_later_names(
    _auth_headers: dict[str, str],
) -> None:
    async with api_client() as client:
        response = await client.get(
            _DRIFT,
            params={
                "earlier": "2025-01-01T00:00:00",
                "later": "2025-06-01T00:00:00",
            },
            headers=_auth_headers,
        )

    assert response.status_code == 400
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert {"from", "to"} <= {field["field"] for field in body["error"]["fields"]}


async def test_drift_rejects_to_before_from_with_the_standard_envelope(
    _auth_headers: dict[str, str],
) -> None:
    async with api_client() as client:
        response = await client.get(
            _DRIFT,
            params={"from": "2025-06-01T00:00:00", "to": "2025-01-01T00:00:00"},
            headers=_auth_headers,
        )

    assert response.status_code == 400
    body = response.json()
    assert body["success"] is False
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["message"] == "'to' must be after 'from'"
