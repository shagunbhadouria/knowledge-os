"""UTC normalization helpers for timestamps returned by the API."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

_TIMESTAMP_KEYS = frozenset({"at", "timestamp", "valid_from", "valid_until"})


def _is_timestamp_key(key: str) -> bool:
    return key in _TIMESTAMP_KEYS or key.endswith("_at")


def to_utc_datetime(value: Any) -> datetime | None:
    """Parse a stored timestamp and return an aware UTC datetime, or None."""
    if value is None:
        return None
    if hasattr(value, "to_native") and not isinstance(value, datetime):
        try:
            value = value.to_native()
        except Exception:  # noqa: BLE001
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def utc_iso(value: Any) -> str:
    """Return an explicit-offset ISO string. Keep unparseable strings as-is."""
    parsed = to_utc_datetime(value)
    if parsed is None:
        return "" if value is None else str(value)
    return parsed.isoformat()


def utc_iso_opt(value: Any) -> str | None:
    """Return None for None, otherwise an explicit-offset ISO string."""
    if value is None:
        return None
    return utc_iso(value)


def normalize_timestamp_fields(value: Any) -> Any:
    """Recursively normalize timestamp fields and datetime values in a payload."""
    if isinstance(value, dict):
        result: dict[Any, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and _is_timestamp_key(key):
                result[key] = None if item is None else utc_iso(item)
            else:
                result[key] = normalize_timestamp_fields(item)
        return result
    if isinstance(value, list):
        return [normalize_timestamp_fields(item) for item in value]
    if isinstance(value, tuple):
        return tuple(normalize_timestamp_fields(item) for item in value)
    if isinstance(value, datetime):
        return utc_iso(value)
    if hasattr(value, "to_native") and not isinstance(value, datetime):
        return utc_iso(value)
    return value


__all__ = [
    "normalize_timestamp_fields",
    "to_utc_datetime",
    "utc_iso",
    "utc_iso_opt",
]
