"""Read-time collapse of Entity activity across ALIAS_OF merges."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


def _time_key(value: Any) -> datetime | None:
    """Comparable UTC datetime for timestamps from Neo4j or Mongo."""
    if value is None:
        return None
    if hasattr(value, "to_native"):
        value = value.to_native()
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def merge_entity_activity(
    rows: list[dict[str, Any]], alias_map: dict[str, str]
) -> list[dict[str, Any]]:
    """Group Entity activity rows by canonical root and keep the newest time."""
    roots: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("canonical_name") or "")
        if not name:
            continue
        root = alias_map.get(name, name)
        current = roots.get(root)
        value = row.get("last_active_at")
        current_key = _time_key(current.get("last_active_at")) if current else None
        value_key = _time_key(value)
        if current is None or (
            value_key is not None and (current_key is None or value_key > current_key)
        ):
            roots[root] = {"canonical_name": root, "last_active_at": value}
    return list(roots.values())


__all__ = ["merge_entity_activity"]
