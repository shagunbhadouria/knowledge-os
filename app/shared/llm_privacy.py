"""One boundary for evidence sent to an external LLM.

Content whose privacy was decided only by the keyword layer (because the
local Ollama classifier was unavailable) is marked `unvetted` when it is
stored. It must never enter an external LLM prompt. Every query-time call
site passes its evidence items through `filter_to_llm` first.

`filter_to_llm` checks the marker copied on the item. When a retrieval path
did not copy the marker, the boundary looks the stored Neo4j marker up by
node id. If that lookup cannot prove the item is vetted, the item is blocked.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.shared.logger import get_logger

logger = get_logger(__name__)

UNVETTED_KEY = "unvetted"

_LOOKUP_PREFIXES: dict[str, str] = {
    "concept": "Concept",
    "decision": "Decision",
    "source": "Source",
    "question": "Question",
}

_LOOKUP_CYPHERS: dict[str, str] = {
    "concept": (
        "MATCH (n:Concept) WHERE n.name IN $values "
        "RETURN 'concept:' + n.name AS id, coalesce(n.unvetted, false) AS unvetted"
    ),
    "decision": (
        "MATCH (n:Decision) WHERE n.uid IN $values "
        "RETURN 'decision:' + n.uid AS id, coalesce(n.unvetted, false) AS unvetted"
    ),
    "source": (
        "MATCH (n:Source) WHERE n.external_id IN $values "
        "RETURN 'source:' + n.external_id AS id, "
        "coalesce(n.unvetted, false) AS unvetted"
    ),
    "question": (
        "MATCH (n:Question) WHERE n.uid IN $values "
        "RETURN 'question:' + n.uid AS id, coalesce(n.unvetted, false) AS unvetted"
    ),
}


def stored_marker(item: dict[str, Any]) -> bool | None:
    """The marker copied on the item, or None when no boolean was copied."""

    if isinstance(item.get(UNVETTED_KEY), bool):
        return bool(item[UNVETTED_KEY])
    props = item.get("properties")
    if isinstance(props, dict) and isinstance(props.get(UNVETTED_KEY), bool):
        return bool(props[UNVETTED_KEY])
    return None


def is_unvetted(item: dict[str, Any]) -> bool:
    """True when the item carries an unvetted marker."""

    return stored_marker(item) is True


def partition_for_external_llm(
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split evidence by the marker copied on each item."""

    allowed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for item in items:
        (blocked if is_unvetted(item) else allowed).append(item)
    return allowed, blocked


def _split_id(node_id: str) -> tuple[str, str] | None:
    prefix, sep, value = node_id.partition(":")
    if not sep or not value or prefix not in _LOOKUP_PREFIXES:
        return None
    return prefix, value


def _item_ids(item: dict[str, Any]) -> list[str]:
    props = item.get("properties")
    path_ids = props.get("path_node_ids") if isinstance(props, dict) else None
    if isinstance(path_ids, list) and path_ids:
        return [str(value) for value in path_ids]
    raw = item.get("id")
    return [str(raw)] if isinstance(raw, str) and raw else []


async def _lookup_stored_markers(
    items: list[dict[str, Any]], driver: AsyncDriver | None
) -> dict[str, bool]:
    """Read the stored Neo4j `unvetted` marker for every item id."""

    grouped: dict[str, set[str]] = {}
    for item in items:
        for node_id in _item_ids(item):
            split = _split_id(node_id)
            if split is not None:
                grouped.setdefault(split[0], set()).add(split[1])
    if not grouped:
        return {}
    try:
        if driver is None:
            from app.database.neo4j import get_driver

            driver = get_driver()
        found: dict[str, bool] = {}
        async with driver.session() as session:
            for prefix, values in grouped.items():
                result = await session.run(
                    _LOOKUP_CYPHERS[prefix], values=sorted(values)
                )
                for record in await result.data():
                    identifier = record.get("id")
                    if isinstance(identifier, str):
                        found[identifier] = bool(record.get("unvetted"))
        return found
    except Exception as exc:  # noqa: BLE001 - lookup failure must fail closed
        logger.warning(
            "query.unvetted_marker_lookup_failed",
            error=type(exc).__name__,
            detail=str(exc),
        )
        return {}


def _stored_marker_for_item(
    item: dict[str, Any], found: dict[str, bool]
) -> bool | None:
    ids = _item_ids(item)
    if not ids or any(identifier not in found for identifier in ids):
        return None
    return any(found[identifier] for identifier in ids)


async def filter_to_llm(
    items: list[dict[str, Any]], *, driver: AsyncDriver | None = None
) -> list[dict[str, Any]]:
    """Allowed items for an external prompt, checking missing markers in storage."""

    allowed: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for item in items:
        marker = stored_marker(item)
        if marker is True:
            blocked.append(item)
        elif marker is False:
            allowed.append(item)
        else:
            pending.append(item)

    if pending:
        found = await _lookup_stored_markers(pending, driver)
        for item in pending:
            marker = _stored_marker_for_item(item, found)
            if marker is True:
                blocked.append(item)
            elif marker is False:
                allowed.append(item)
            else:
                logger.warning(
                    "query.unvetted_marker_missing_fail_closed",
                    node_id=str(item.get("id", "")),
                )
                blocked.append(item)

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
    "stored_marker",
]
