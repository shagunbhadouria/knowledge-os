"""FastAPI app factory for OmniRAG.

Rule R-39: this file registers wiring only, no business logic, no
route handlers beyond /health. Kept under 80 lines (Blueprint 3.1).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from slowapi.middleware import SlowAPIMiddleware

from app.auth.repository import ensure_indexes as ensure_user_indexes
from app.auth.routes import router as auth_router
from app.database import mongodb, neo4j, redis
from app.graph.routes import router as graph_router
from app.ingestion.routes import router as ingestion_router
from app.intelligence.routes import router as intelligence_router
from app.query.routes import router as query_router
from app.shared.health import router as health_router
from app.shared.limiter import limiter
from app.shared.logger import get_logger
from app.shared.middleware import (
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
    install_cors,
    install_error_handlers,
)

logger = get_logger(__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open DB singletons on startup, close on shutdown. Singletons
    connect lazily (Phase 3); GET /health reports real connectivity.
    ensure_user_indexes() is wrapped: a MongoDB outage at boot must
    not crash the process (Blueprint 2.6). See CHANGELOG for detail."""

    neo4j.get_driver()
    mongodb.get_client()
    redis.get_client()
    try:
        await ensure_user_indexes()
    except Exception as exc:  # noqa: BLE001 - startup must not crash on this
        logger.error(
            "startup.ensure_user_indexes_failed", error=str(exc), exc_info=True
        )
    yield
    await neo4j.close_driver()
    await mongodb.close_client()
    await redis.close_client()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""

    app = FastAPI(title="OmniRAG", version="1.0.0", lifespan=_lifespan)
    app.state.limiter = limiter

    # Middleware order matters: outermost added last. CORS must wrap
    # everything; request context must be innermost so every log line
    # (including ones from the error handlers) has a correlation_id.
    # SlowAPIMiddleware must be present for @limiter.limit(...) route
    # decorators to actually enforce anything - the decorator alone
    # only registers the limit, this middleware is what checks it.
    install_cors(app)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SlowAPIMiddleware)
    install_error_handlers(app)

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(ingestion_router)
    app.include_router(query_router)
    app.include_router(graph_router)
    app.include_router(intelligence_router)

    return app
