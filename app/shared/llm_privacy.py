"""One boundary for evidence sent to an external LLM.

Content whose privacy was decided only by the keyword layer (because the
local Ollama classifier was unavailable) is marked `unvetted` when it is
stored. It must never enter an external LLM prompt. Every query-time call
site passes its evidence items through `partition_for_external_llm` first.
"""

from __future__ import annotations

from typing import Any

from app.shared.logger import get_logger

logger = get_logger(__name__)

UNVETTED_KEY = "unvetted"


def is_unvetted(item: dict[str, Any]) -> bool:
    """True when the item or its properties carry the unvetted marker."""

    if item.get(UNVETTED_KEY) is True:
        return True
    props = item.get("properties")
    return isinstance(props, dict) and props.get(UNVETTED_KEY) is True


def partition_for_external_llm(
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split evidence into (allowed, blocked) for an external prompt."""

    allowed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for item in items:
        (blocked if is_unvetted(item) else allowed).append(item)
    return allowed, blocked


def filter_to_llm(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Allowed items for an external prompt, logging what was excluded."""

    allowed, blocked = partition_for_external_llm(items)
    if blocked:
        logger.warning(
            "query.unvetted_evidence_excluded_from_llm",
            excluded=len(blocked),
            allowed=len(allowed),
        )
    return allowed


__all__ = [
    "UNVETTED_KEY",
    "filter_to_llm",
    "is_unvetted",
    "partition_for_external_llm",
]
