"""Tests for POST /auth/google and POST /auth/refresh (Phase 4).

Real-service proof (RS256 signing, Redis-backed rotation, actual
Google endpoint verification) lives in app/auth/test_jwt_service.py
and app/auth/test_repository.py, which exercise real crypto against
fakeredis/a real MongoDB. This file follows the established route-test
convention (app/test_graph_routes_phase3.py): mock at the
service/jwt_service boundary, verify HTTP status/envelope/header
behavior only.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.auth import jwt_service, routes
from app.shared.errors import (
    InvalidOAuthCodeError,
    TokenExpiredError,
    UnauthorizedError,
)
from app.shared.limiter import limiter
from app.testing_support import api_client


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """slowapi's Limiter keeps its counters in an in-memory store keyed
    by client IP - every TestClient request in this process shares
    127.0.0.1, so without a reset, rate-limit budget leaks across
    tests in this file (confirmed: tests passed individually, failed
    only when run as a full file - order-dependent state leak, not a
    rate-limiting bug). Reset before each test, not after, so a
    failed test doesn't leave a dirty counter for the next one."""

    limiter.reset()


async def test_google_exchange_returns_token_envelope_on_success() -> None:
    """CR-03 resolved (user confirmed Option B, this session): every
    success response wraps its payload in {success, data, error,
    meta}. Previously unwrapped, matching the per-endpoint tables
    instead - see CHANGELOG's CR-03 entries for the full history of
    that now-superseded provisional decision."""

    fake_pair = jwt_service.TokenPair(
        access_token="fake.access.token",
        refresh_token="fake-refresh-token",
        email="a@b.com",
        name="Alice",
        workspace_id="default",
    )
    with patch.object(
        routes, "exchange_google_code", new=AsyncMock(return_value=fake_pair)
    ):
        async with api_client() as client:
            response = await client.post(
                "/api/v1/auth/google", json={"code": "valid-code"}
            )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["error"] is None
    assert body["meta"]["version"] == "v1"
    assert body["meta"]["request_id"]
    assert body["data"]["token"] == "fake.access.token"
    assert body["data"]["refresh_token"] == "fake-refresh-token"
    assert body["data"]["user"] == {
        "email": "a@b.com",
        "name": "Alice",
        "workspace_id": "default",
    }


async def test_google_exchange_missing_code_returns_400_validation_error() -> None:
    async with api_client() as client:
        response = await client.post("/api/v1/auth/google", json={})

    assert response.status_code == 400
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert any(f["field"] == "code" for f in body["error"]["fields"])


async def test_google_exchange_invalid_code_returns_400_invalid_oauth_code() -> None:
    with patch.object(
        routes,
        "exchange_google_code",
        new=AsyncMock(
            side_effect=InvalidOAuthCodeError("Google OAuth code exchange failed.")
        ),
    ):
        async with api_client() as client:
            response = await client.post(
                "/api/v1/auth/google", json={"code": "expired-or-bad-code"}
            )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_OAUTH_CODE"


async def test_refresh_returns_new_token_pair_on_success() -> None:
    fake_pair = jwt_service.TokenPair(
        access_token="new.access.token", refresh_token="new-refresh-token"
    )
    with patch.object(
        routes, "rotate_refresh_token", new=AsyncMock(return_value=fake_pair)
    ):
        async with api_client() as client:
            response = await client.post(
                "/api/v1/auth/refresh", json={"refresh_token": "old-refresh-token"}
            )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"] == {
        "token": "new.access.token",
        "refresh_token": "new-refresh-token",
    }


async def test_refresh_missing_field_returns_400_validation_error() -> None:
    async with api_client() as client:
        response = await client.post("/api/v1/auth/refresh", json={})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_refresh_invalid_token_returns_401_unauthorized() -> None:
    with patch.object(
        routes,
        "rotate_refresh_token",
        new=AsyncMock(
            side_effect=UnauthorizedError(
                "Refresh token is invalid or has already been used."
            )
        ),
    ):
        async with api_client() as client:
            response = await client.post(
                "/api/v1/auth/refresh", json={"refresh_token": "bad-or-reused-token"}
            )

    # Phase 4 exit criterion: never 500 on an invalid/expired token.
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"


async def test_refresh_expired_token_returns_401_token_expired_never_500() -> None:
    with patch.object(
        routes,
        "rotate_refresh_token",
        new=AsyncMock(side_effect=TokenExpiredError("Access token has expired.")),
    ):
        async with api_client() as client:
            response = await client.post(
                "/api/v1/auth/refresh", json={"refresh_token": "some-token"}
            )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "TOKEN_EXPIRED"


async def test_google_endpoint_enforces_rate_limit_with_retry_after_header() -> None:
    """Blueprint 2.4: 20/min on /auth/google. Phase 4 exit criterion:
    'Rate limit tested - returns 429 with Retry-After header.'"""

    fake_pair = jwt_service.TokenPair(access_token="t", refresh_token="r")
    with patch.object(
        routes, "exchange_google_code", new=AsyncMock(return_value=fake_pair)
    ):
        async with api_client() as client:
            responses = [
                await client.post("/api/v1/auth/google", json={"code": "c"})
                for _ in range(21)
            ]

    assert [r.status_code for r in responses[:20]] == [200] * 20
    last = responses[20]
    assert last.status_code == 429
    assert last.json()["error"]["code"] == "RATE_LIMIT"
    assert "retry-after" in last.headers


async def test_refresh_endpoint_enforces_rate_limit_with_retry_after_header() -> None:
    """Blueprint 2.4: 30/min on /auth/refresh."""

    with patch.object(
        routes,
        "rotate_refresh_token",
        new=AsyncMock(side_effect=UnauthorizedError("bad token")),
    ):
        async with api_client() as client:
            responses = [
                await client.post("/api/v1/auth/refresh", json={"refresh_token": "x"})
                for _ in range(31)
            ]

    assert [r.status_code for r in responses[:30]] == [401] * 30
    last = responses[30]
    assert last.status_code == 429
    assert "retry-after" in last.headers
