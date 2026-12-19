"""Semantic drift detection and narration.

Blueprint 8.2 / Phase 9: detect whether a concept's knowledge graph
changed between two timestamps and produce a structured summary.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.shared.logger import get_logger

logger = get_logger(__name__)

_TEXT_KEYS = (
    "statement",
    "text",
    "name",
    "canonical_name",
    "content_preview",
    "uid",
    "external_id",
)


def _node_label(node: dict[str, Any]) -> str:
    """Human-readable text for a changed node."""

    for key in _TEXT_KEYS:
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "unknown"


async def detect_drift(
    concept: str,
    from_ts: datetime,
    to_ts: datetime,
) -> dict[str, Any]:
    """Detect drift for a concept between two timestamps.

    Returns a dict with:
      - drift_detected: bool
      - summary: str
      - changes: list of changed nodes
      - older_valid: list of nodes that were valid at the earlier timestamp
    """
    from app.graph import temporal_repository

    drift = await temporal_repository.drift_at_timestamp(concept, from_ts, to_ts)
    changes = drift["changes"]
    older_valid = drift["older_valid"]

    # Determine if drift actually occurred
    drift_detected = len(changes) > 0

    # Build structured diff summary
    change_summaries: list[str] = []
    readable_changes: list[dict[str, Any]] = []
    for node in changes:
        change_type = "closed" if node in older_valid else "newly_appearing"
        label = _node_label(node)
        change_summaries.append(f"{change_type}: {label}")
        readable_changes.append({**node, "change": change_type, "label": label})

    summary = "; ".join(change_summaries) if change_summaries else "no changes"

    return {
        "drift_detected": drift_detected,
        "summary": summary,
        "changes": readable_changes,
        "older_valid": older_valid,
    }
