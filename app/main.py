"""FastAPI app factory for OmniRAG.

Rule R-39: this file registers wiring only, no business logic, no
route handlers beyond /health. (Blueprint 3.1 aspires to under 80 lines;
with Phase 6's embedding warmup this is 91. The extra lines are import
statements, not logic — flagged rather than silently violating the
aspiration.)
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from slowapi.middleware import SlowAPIMiddleware

from app.auth.repository import ensure_indexes as ensure_user_indexes
from app.auth.routes import router as auth_router
from app.database import mongodb, neo4j, redis
from app.entity_resolution import stage2_semantic
from app.graph.routes import router as graph_router
from app.ingestion.lifecycle import start_ingestion, stop_ingestion
from app.ingestion.privacy_classifier import log_privacy_model_status
from app.ingestion.routes import router as ingestion_router
from app.intelligence.community_verification import (
    router as generated_documents_router,
)
from app.intelligence.routes import router as intelligence_router
from app.query.routes import router as query_router
from app.shared import llm_client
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
    """Open DB singletons, start the ingestion consumer, close all on
    shutdown. A DB outage must not crash boot (Blueprint 2.6)."""
    neo4j.get_driver()
    mongodb.get_client()
    redis.get_client()
    try:
        await ensure_user_indexes()
    except Exception as exc:  # noqa: BLE001 - startup must not crash on this
        logger.error(
            "startup.ensure_user_indexes_failed", error=str(exc), exc_info=True
        )
    try:
        await mongodb.ensure_entity_resolution_indexes()
    except Exception as exc:  # noqa: BLE001 - same policy as above
        logger.error(
            "startup.ensure_entity_resolution_indexes_failed",
            error=str(exc),
            exc_info=True,
        )
    # Blueprint Phase 6: "model loaded as singleton on server startup —
    # model warmup so first call is not slow". In a thread because loading
    # torch blocks; not fatal if it fails, because resolution then reports
    # stage 2 unavailable and keeps working on stages 1 and 3.
    try:
        await asyncio.to_thread(stage2_semantic.warmup)
    except stage2_semantic.EmbeddingUnavailableError as exc:
        logger.warning("startup.embedding_warmup_unavailable", error=str(exc))
    # Blueprint 8.1: without the local Ollama model, privacy
    # classification falls back to keywords. Log that at boot so the
    # manual `make pull-models` step cannot be missed silently.
    await log_privacy_model_status()
    ingestion = start_ingestion()
    # Blueprint Phase 9: start KTD monitor loop as background task
    from app.database.neo4j import get_driver as _get_neo4j_driver
    from app.intelligence.ktd_generator import ktd_monitor_loop

    _ktd_driver = _get_neo4j_driver()
    ktd_task = None
    if _ktd_driver is not None:
        ktd_task = asyncio.create_task(ktd_monitor_loop(_ktd_driver))
    yield
    if ktd_task is not None:
        ktd_task.cancel()
        try:
            await ktd_task
        except asyncio.CancelledError:
            pass
    await stop_ingestion(ingestion)
    await llm_client.close_client()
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
    app.include_router(generated_documents_router)
    app.include_router(intelligence_router)

    return app
