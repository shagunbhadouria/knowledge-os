"""GET /api/v1/health - reports status of every downstream dependency
(R-89).

Blueprint 2.4 lists this endpoint in the same table as every other
route, under the same /api/v1/ base URL, with no stated exception,
so it is mounted at /api/v1/health to match the locked contract
literally (Rule R-68: do not silently deviate from a Blueprint
decision).

CR-03 RESOLVED (Option B, this session - see CHANGELOG): user
confirmed every response wraps its payload in Envelope[X]. This
endpoint was missed in that session's initial 14-route sweep because
it lives outside app/*/routes.py in its own shared module - caught
during a full Phase 4 completeness audit and fixed here rather than
left inconsistent with every other endpoint.

Phase 4 audit (this session): this endpoint also had no slowapi rate
limiting despite RATE_LIMIT_HEALTH already existing in
app/shared/constants.py (200/min per Blueprint 2.4's own table) and
Phase 4's deliverable list explicitly saying "slowapi... on all public
endpoints" - /health is public (Auth: None) and was the one endpoint
missed. Fixed here.

Phase 3: mongodb, neo4j, and redis now report real connectivity via
each database module's verify_connectivity() (Mongo ping, Neo4j
RETURN 1, Redis PING) instead of an unconditional "starting". ollama
stays "starting" until Phase 5 wires a real /api/tags probe - Ollama
has no client library in this codebase yet, so faking a check for it
now would be worse than an honest placeholder.
"""

from typing import Literal

from fastapi import APIRouter, Request, Response

from app.database import mongodb, neo4j, ollama, redis
from app.shared.constants import RATE_LIMIT_HEALTH
from app.shared.limiter import limiter
from app.shared.schemas import Envelope, HealthResponse

router = APIRouter(prefix="/api/v1", tags=["health"])

ServiceState = Literal["healthy", "unhealthy", "starting"]


async def _check_mongodb() -> ServiceState:
    """Real Motor client ping (Rule R-89)."""
    return "healthy" if await mongodb.verify_connectivity() else "unhealthy"


async def _check_neo4j() -> ServiceState:
    """Real Neo4j driver `RETURN 1` round trip (Rule R-89)."""
    return "healthy" if await neo4j.verify_connectivity() else "unhealthy"


async def _check_redis() -> ServiceState:
    """Real redis-py PING (Rule R-89)."""
    return "healthy" if await redis.verify_connectivity() else "unhealthy"


async def _check_ollama() -> ServiceState:
    """Real Ollama /api/tags probe."""
    return "healthy" if await ollama.verify_connectivity() else "unhealthy"


@router.get("/health", response_model=Envelope[HealthResponse])
@limiter.limit(RATE_LIMIT_HEALTH)
async def health(request: Request, response: Response) -> Envelope[HealthResponse]:
    """Return overall and per-service health. Never requires auth.

    request: Request and response: Response are both required by
    slowapi's @limiter.limit decorator with headers_enabled=True,
    same as every other route in this codebase (see
    app/auth/routes.py's docstring for the full explanation, verified
    via slowapi.extension's async_wrapper source). Confirmed by
    actually running app/test_health.py against an initial draft of
    this route that omitted `response` - it failed with:
    "Exception: parameter response must be an instance of
    starlette.responses.Response" - not by assuming the same
    reasoning as the other routes would transfer without checking.
    """
    services: dict[str, ServiceState] = {
        "mongodb": await _check_mongodb(),
        "neo4j": await _check_neo4j(),
        "redis": await _check_redis(),
        "ollama": await _check_ollama(),
    }

    if all(state == "healthy" for state in services.values()):
        overall: Literal["healthy", "degraded", "starting"] = "healthy"
    elif any(state == "unhealthy" for state in services.values()):
        overall = "degraded"
    else:
        overall = "starting"

    # Measure memory usage (Phase 11: check if 512 MB is enough)
    import resource

    memory_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    if memory_mb < 1.0:
        # macOS reports in bytes
        ru = resource.getrusage(resource.RUSAGE_SELF)
        memory_mb = ru.ru_maxrss / (1024.0 * 1024.0)

    data = HealthResponse(
        status=overall, services=services, memory_mb=round(memory_mb, 1)
    )
    return Envelope.ok(data, request_id=request.state.request_id)


@router.get("/ready", response_model=Envelope[HealthResponse])
@limiter.limit(RATE_LIMIT_HEALTH)
async def ready(request: Request, response: Response) -> Envelope[HealthResponse]:
    """Readiness probe: returns 503 when MongoDB, Neo4j or Redis is down.

    Ollama is optional and never fails readiness.
    """
    services: dict[str, ServiceState] = {
        "mongodb": await _check_mongodb(),
        "neo4j": await _check_neo4j(),
        "redis": await _check_redis(),
        "ollama": await _check_ollama(),
    }

    critical_services = ["mongodb", "neo4j", "redis"]
    all_critical_healthy = all(services[s] == "healthy" for s in critical_services)

    overall: Literal["healthy", "degraded", "starting"] = (
        "healthy" if all_critical_healthy else "degraded"
    )

    import resource

    memory_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    if memory_mb < 1.0:
        ru = resource.getrusage(resource.RUSAGE_SELF)
        memory_mb = ru.ru_maxrss / (1024.0 * 1024.0)

    data = HealthResponse(
        status=overall, services=services, memory_mb=round(memory_mb, 1)
    )

    if not all_critical_healthy:
        response.status_code = 503

    return Envelope.ok(data, request_id=request.state.request_id)
