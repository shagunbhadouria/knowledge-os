"""Redis query cache helpers (Blueprint 2.7)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time
from typing import Any

from neo4j.time import Date as Neo4jDate
from neo4j.time import DateTime as Neo4jDateTime
from neo4j.time import Duration as Neo4jDuration
from neo4j.time import Time as Neo4jTime

from app.shared.constants import QUERY_CACHE_TTL_SECONDS
from app.shared.logger import get_logger
from app.shared.redis_metrics import record_redis_command

logger = get_logger(__name__)


def _normalize_question(question: str) -> str:
    """Lowercase, strip and collapse whitespace, for the cache key."""

    return " ".join(question.strip().lower().split())


def _json_ready(value: Any) -> Any:
    """Convert temporal values and containers into JSON-ready values."""

    if isinstance(value, Neo4jDateTime | Neo4jDate | Neo4jTime):
        return value.to_native().isoformat()
    if isinstance(value, Neo4jDuration):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_json_ready(item) for item in value]
    return value


def _cache_key(
    question: str,
    filters: Any | None,
    version: int = 1,
    *,
    web_fallback_enabled: bool = False,
) -> str:
    """The Redis cache key for one question, filter set and answer mode."""

    normalized = _normalize_question(question)
    filters_json = json.dumps(filters, sort_keys=True) if filters else ""
    composite = f"{normalized}{filters_json}{version}{int(web_fallback_enabled)}"
    return f"query:{hashlib.sha256(composite.encode()).hexdigest()}"


async def get_cached_query(
    redis_client: Any,
    question: str,
    filters: Any | None,
    version: int = 1,
    *,
    web_fallback_enabled: bool = False,
) -> dict[str, Any] | None:
    """Return a cached result dict, or None on a miss."""

    key = _cache_key(
        question, filters, version, web_fallback_enabled=web_fallback_enabled
    )
    record_redis_command("get")
    raw = await redis_client.get(key)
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
    *,
    web_fallback_enabled: bool = False,
) -> None:
    """Store a query result with the configured TTL."""

    key = _cache_key(
        question, filters, version, web_fallback_enabled=web_fallback_enabled
    )
    payload = json.dumps(_json_ready(result))
    record_redis_command("set")
    await redis_client.set(
        key,
        payload,
        ex=QUERY_CACHE_TTL_SECONDS,
    )


async def _get_cache_version(client: Any) -> int:
    """Read the cache-version counter, defaulting to 1."""
    try:
        raw = await client.get("cache:version:counter")
        if raw is None:
            return 1
        return int(raw) + 1
    except Exception:
        return 1


async def check_query_cache(
    question: str,
    filters: Any | None,
    *,
    web_fallback_enabled: bool = False,
) -> dict[str, Any] | None:
    """Read the cache, logging (not raising) Redis failures."""
    try:
        from app.database.redis import get_client

        client = get_client()
        version = await _get_cache_version(client)
        cached = await get_cached_query(
            client,
            question,
            filters,
            version,
            web_fallback_enabled=web_fallback_enabled,
        )
        if cached is not None:
            logger.info("query.cache_hit", question=question[:50])
        return cached
    except Exception:
        logger.warning("query.cache_check_failed", exc_info=True)
        return None


async def store_query_cache(
    question: str,
    filters: Any | None,
    version: int = 1,
    result: dict[str, Any] | None = None,
    *,
    web_fallback_enabled: bool = False,
) -> None:
    """Write the cache, logging (not raising) Redis failures."""
    try:
        from app.database.redis import get_client

        client = get_client()
        effective_version = version
        if effective_version == 1:
            effective_version = await _get_cache_version(client)
        if result is None:
            result = {}
        await set_cached_query(
            client,
            question,
            filters,
            effective_version,
            result,
            web_fallback_enabled=web_fallback_enabled,
        )
    except Exception:
        logger.warning("query.cache_store_failed", exc_info=True)


async def invalidate_query_cache(redis_client: Any) -> None:
    """Invalidate all cached query results (Phase 10)."""

    try:
        record_redis_command("scan")
        keys = [key async for key in redis_client.scan_iter(match="query:*")]
        if keys:
            record_redis_command("delete")
            await redis_client.delete(*keys)
    except Exception:
        logger.error("query.cache_invalidation_failed_alert", exc_info=True)
        try:
            await redis_client.incr("cache:version:counter")
        except Exception:
            logger.error("query.cache_version_bump_failed", exc_info=True)
