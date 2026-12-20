"""Redis query cache helpers (Blueprint 2.7)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.shared.constants import CACHE_VERSION, QUERY_CACHE_TTL_SECONDS
from app.shared.logger import get_logger

logger = get_logger(__name__)


def _normalize_question(question: str) -> str:
    """Lowercase, strip and collapse whitespace, for the cache key."""

    return " ".join(question.strip().lower().split())


def _cache_key(question: str, filters: Any | None, version: int = 1) -> str:
    """The Redis cache key for one question and filter set."""

    normalized = _normalize_question(question)
    filters_json = json.dumps(filters, sort_keys=True) if filters else ""
    composite = f"{normalized}{filters_json}{CACHE_VERSION}"
    return f"query:{hashlib.sha256(composite.encode()).hexdigest()}"


async def get_cached_query(
    redis_client: Any, question: str, filters: Any | None, version: int = 1
) -> dict[str, Any] | None:
    """Return a cached result dict, or None on a miss."""

    raw = await redis_client.get(_cache_key(question, filters, version))
    if raw is None:
        return None
    try:
        parsed: Any = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def set_cached_query(
    redis_client: Any,
    question: str,
    filters: Any | None,
    version: int,
    result: dict[str, Any],
) -> None:
    """Store a query result with the configured TTL."""

    await redis_client.set(
        _cache_key(question, filters, version),
        json.dumps(result),
        ex=QUERY_CACHE_TTL_SECONDS,
    )


async def invalidate_query_cache(redis_client: Any) -> None:
    """Invalidate all cached query results (Phase 10)."""

    try:
        keys = [key async for key in redis_client.scan_iter(match="query:*")]
        if keys:
            await redis_client.delete(*keys)
    except Exception:
        logger.warning("query.cache_invalidation_failed", exc_info=True)
