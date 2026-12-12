"""Temporal ranking and filtering for retrieval results.

Rule R-54: pure Python, no Neo4j Cypher, no framework dependencies.
This module applies temporal validity windows to retrieval results.

Phase 7 contract: filter out nodes whose valid_until < now (outdated),
and rank recent nodes higher for current-state queries.

Blueprint 8.2: "Temporal filtering — outdated nodes ranked lower for
current-state queries".
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def _value(item: dict[str, Any], key: str) -> Any:
    """A field from the result, falling back to its nested properties.

    Retrieval results keep the node's own properties under `properties`
    (app/retrieval/results.py); reading only the top level meant every
    temporal filter saw None and no outdated node was ever removed.
    """

    if key in item:
        return item[key]
    props = item.get("properties")
    if isinstance(props, dict):
        return props.get(key)
    return None


def filter_temporal(
    results: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    source_type: str | None = None,
) -> list[dict[str, Any]]:
    """Filter retrieval results by temporal validity and query filters.

    - Removes nodes whose valid_until is set and < now (outdated).
    - Applies date_from/date_to filters on valid_from.
    - Applies source_type filter if provided.
    - Sorts remaining by valid_from descending (most recent first).

    Returns a filtered, re-sorted list.
    """
    if now is None:
        now = datetime.now(UTC)

    filtered: list[dict[str, Any]] = []
    for item in results:
        valid_until = _value(item, "valid_until")
        if valid_until is not None and _to_datetime(valid_until) < now:
            continue

        valid_from = _value(item, "valid_from")
        if date_from is not None and valid_from is not None:
            if _to_datetime(valid_from) < _to_datetime(date_from):
                continue
        if date_to is not None and valid_from is not None:
            if _to_datetime(valid_from) > _to_datetime(date_to):
                continue

        if source_type is not None:
            item_source = _value(item, "source_type") or _value(item, "source")
            if item_source is not None and item_source != source_type:
                continue

        filtered.append(item)

    def _key(x: dict[str, Any]) -> datetime:
        value = _value(x, "valid_from")
        if value is None:
            return datetime.min.replace(tzinfo=UTC)
        return _to_datetime(value)

    filtered.sort(key=_key, reverse=True)
    return filtered


def temporal_score_adjustment(
    results: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    decay_days: int = 365,
) -> list[dict[str, Any]]:
    """Apply a temporal decay score adjustment to retrieval results.

    Multiplies each result's score by a decay factor based on age:
        factor = 1 / (1 + age_days / decay_days)
    where age_days = (now - valid_from).days.

    Returns results with an adjusted "temporal_score" field added.
    """
    if now is None:
        now = datetime.now(UTC)

    for item in results:
        valid_from = _value(item, "valid_from")
        if valid_from is not None:
            age_days = max(0, (now - _to_datetime(valid_from)).days)
            factor = 1.0 / (1.0 + age_days / decay_days)
            base_score = item.get("fused_score", item.get("relevance", 1.0))
            item["temporal_score"] = round(base_score * factor, 6)
        else:
            item["temporal_score"] = item.get("fused_score", 1.0)

    return results


def _to_datetime(value: Any) -> datetime:
    """Coerce a string or datetime to a timezone-aware datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(UTC)


__all__ = ["filter_temporal", "temporal_score_adjustment"]
