"""Tests for GET /health — Phase 2 exit criterion, extended in Phase 3.

Split from a single 455-line app/test_health.py during the Phase 3
R-16 cleanup (Rule R-16: no file longer than 300 lines) — see
CHANGELOG. The other former sections of this file now live in:
  - app/test_route_stubs.py         (Phase 2 501-stub coverage)
  - app/test_error_envelope.py      (generic envelope/error-handler seams)
  - app/test_graph_routes_phase3.py (Phase 3 real workspace/graph routes)
No test behavior changed — this is a pure file split, not a rewrite.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.database import mongodb, neo4j, ollama, redis
from app.shared.limiter import limiter
from app.testing_support import api_client


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    """slowapi's Limiter keeps counters in-memory, shared across every
    TestClient request in this process (see app/auth/test_auth.py's
    identical fixture and its docstring for the full explanation of
    why this is needed) - without it, the 201-request burst test below
    would interact with rate-limit budget consumed by other tests in
    this file that also hit /api/v1/health."""

    limiter.reset()


async def test_health_returns_degraded_status_with_service_map() -> None:
    # This test controls exactly which services report healthy/unhealthy
    # via explicit mocks, rather than relying on which real hosts happen
    # to be reachable from wherever pytest runs. Mocking
    # verify_connectivity() directly makes this test assert the app's
    # aggregation logic (any unhealthy -> "degraded") regardless of
    # where or how it's executed.
    with (
        patch.object(mongodb, "verify_connectivity", new=AsyncMock(return_value=False)),
        patch.object(neo4j, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(redis, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(ollama, "verify_connectivity", new=AsyncMock(return_value=True)),
    ):
        async with api_client() as client:
            response = await client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["status"] == "degraded"
    assert body["services"]["mongodb"] == "unhealthy"
    assert body["services"]["neo4j"] == "healthy"
    assert body["services"]["redis"] == "healthy"
    assert body["services"]["ollama"] == "healthy"
    assert set(body["services"]) == {"mongodb", "neo4j", "redis", "ollama"}


async def test_health_returns_healthy_status_when_all_real_services_are_up() -> None:
    # Companion case: every dependency healthy -> overall "healthy",
    # not "degraded" or "starting". Ollama stays "starting" by design
    # until Phase 5, so full "healthy" is intentionally untestable
    # until then — this asserts the three real checks succeeding.
    with (
        patch.object(mongodb, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(neo4j, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(redis, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(ollama, "verify_connectivity", new=AsyncMock(return_value=True)),
    ):
        async with api_client() as client:
            response = await client.get("/api/v1/health")

    body = response.json()["data"]
    assert body["services"]["mongodb"] == "healthy"
    assert body["services"]["neo4j"] == "healthy"
    assert body["services"]["redis"] == "healthy"
    assert body["services"]["ollama"] == "healthy"
    assert body["status"] == "healthy"


async def test_health_healthy_in_production_when_ollama_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production with Ollama unreachable must stay overall healthy."""

    import app.config as config_mod

    real_settings = config_mod.get_settings()

    class _ProductionSettings:
        def __init__(self, base: object) -> None:
            self._base = base
            self.node_env = "production"
            self.ollama_enabled = True

        def __getattr__(self, name: str) -> object:
            return getattr(self._base, name)

    monkeypatch.setattr(
        config_mod, "get_settings", lambda: _ProductionSettings(real_settings)
    )

    with (
        patch.object(mongodb, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(neo4j, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(redis, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(
            ollama,
            "verify_connectivity",
            new=AsyncMock(side_effect=ConnectionError("ollama unreachable")),
        ),
    ):
        async with api_client() as client:
            response = await client.get("/api/v1/health")

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["status"] == "healthy"
    assert body["services"]["mongodb"] == "healthy"
    assert body["services"]["neo4j"] == "healthy"
    assert body["services"]["redis"] == "healthy"
    assert body["services"]["ollama"] in ("unhealthy", "disabled")


async def test_response_carries_request_id_header() -> None:
    async with api_client() as client:
        response = await client.get("/api/v1/health")

    assert response.headers.get("X-Request-ID")


async def test_health_enforces_rate_limit_with_retry_after_header() -> None:
    """Phase 4 audit (this session): RATE_LIMIT_HEALTH (200/min,
    Blueprint 2.4) existed in app/shared/constants.py but was never
    actually applied to this route until caught during a full Phase 4
    completeness audit - /health is public and Phase 4's own
    deliverable says "slowapi... on all public endpoints".

    Mocks connectivity checks (same pattern as the other tests in this
    file) rather than hitting real, unreachable-in-this-sandbox
    Mongo/Neo4j/Redis 201 times - an early draft of this test without
    mocking took over several minutes per real connection-timeout
    attempt, multiplied by 201 requests, and had to be corrected
    before it could even finish running once.
    """

    with (
        patch.object(mongodb, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(neo4j, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(redis, "verify_connectivity", new=AsyncMock(return_value=True)),
        patch.object(ollama, "verify_connectivity", new=AsyncMock(return_value=True)),
    ):
        async with api_client() as client:
            responses = [await client.get("/api/v1/health") for _ in range(201)]

    assert [r.status_code for r in responses[:200]] == [200] * 200
    last = responses[200]
    assert last.status_code == 429
    assert "retry-after" in last.headers
