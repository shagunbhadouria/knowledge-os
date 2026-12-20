"""Regression tests for Redis query-cache serialization."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time
from typing import Any

from neo4j.time import Date as Neo4jDate
from neo4j.time import DateTime as Neo4jDateTime
from neo4j.time import Duration as Neo4jDuration
from neo4j.time import Time as Neo4jTime

from app.query.cache import get_cached_query, set_cached_query
from app.shared.constants import QUERY_CACHE_TTL_SECONDS


class _MemoryRedis:
    """Small async Redis stand-in recording set() calls and TTLs."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.data[key] = value
        self.ttls[key] = ex
        return True

    async def get(self, key: str) -> str | None:
        return self.data.get(key)


async def test_query_cache_serializes_neo4j_datetime_in_nested_result() -> None:
    redis = _MemoryRedis()
    result: dict[str, Any] = {
        "answer": "PostgreSQL is a relational database.",
        "citations": [{"source_id": "source:1"}],
        "fused_results": [
            {
                "id": "concept:PostgreSQL",
                "node_type": "Concept",
                "properties": {
                    "name": "PostgreSQL",
                    "valid_from": Neo4jDateTime(2025, 6, 1, 12, 30, 0),
                },
            }
        ],
        "retrieved_context": [
            {
                "properties": {
                    "valid_until": Neo4jDateTime(2025, 12, 31, 23, 59, 59),
                }
            }
        ],
    }

    await set_cached_query(redis, "what is postgresql", None, 1, result)

    key = next(iter(redis.data))
    stored = json.loads(redis.data[key])
    assert stored["fused_results"][0]["properties"]["valid_from"] == (
        "2025-06-01T12:30:00"
    )
    assert stored["retrieved_context"][0]["properties"]["valid_until"] == (
        "2025-12-31T23:59:59"
    )
    assert redis.ttls[key] == QUERY_CACHE_TTL_SECONDS
    assert await get_cached_query(redis, "what is postgresql", None, 1) == stored


async def test_query_cache_serializes_standard_and_neo4j_temporal_values() -> None:
    redis = _MemoryRedis()
    result: dict[str, Any] = {
        "python_datetime": datetime(2025, 1, 2, 3, 4, 5, tzinfo=UTC),
        "python_date": date(2025, 1, 2),
        "python_time": time(3, 4, 5),
        "neo4j_date": Neo4jDate(2025, 1, 2),
        "neo4j_time": Neo4jTime(3, 4, 5),
        "neo4j_duration": Neo4jDuration(months=1),
    }

    await set_cached_query(redis, "temporal serialization", None, 1, result)

    payload = json.loads(next(iter(redis.data.values())))
    assert payload["python_datetime"] == "2025-01-02T03:04:05+00:00"
    assert payload["python_date"] == "2025-01-02"
    assert payload["python_time"] == "03:04:05"
    assert payload["neo4j_date"] == "2025-01-02"
    assert payload["neo4j_time"] == "03:04:05"
    assert payload["neo4j_duration"] == "P1M"
