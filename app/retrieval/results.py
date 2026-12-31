"""One result shape for every retrieval source and the answer builder.

BM25 used to return raw Neo4j property dicts and vector search returned
embedding documents, so RRF had to invent an identity from the whole dict
(and crashed on list values) and the answer builder had to guess which key
held the text. Every source now returns this shape, and every consumer reads
it through these helpers.
"""

from __future__ import annotations

from typing import Any


class RetrievalResultError(ValueError):
    """A retrieval result does not carry a field the pipeline needs."""


_TEXT_KEYS = ("statement", "content_preview", "name", "canonical_name", "text")


def make_item(
    *,
    node_id: str,
    node_type: str,
    text: str,
    score: float,
    origin: str,
    properties: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one retrieval result with every field the pipeline relies on."""

    return {
        "id": str(node_id),
        "node_type": node_type,
        "text": text.strip(),
        "score": float(score),
        "origin": origin,
        "properties": dict(properties or {}),
    }


def item_id(item: dict[str, Any]) -> str:
    """The stable id of a retrieval result. Raises when it is missing.

    RRF used to hash the whole dict when `id` was absent, which crashed on
    list-valued properties and also gave the same node a different id on
    every run.
    """

    value = item.get("id")
    if not isinstance(value, str) or not value:
        raise RetrievalResultError(f"retrieval result has no id (keys: {sorted(item)})")
    return value


def item_text(item: dict[str, Any]) -> str:
    """Human-readable text of a retrieval result, or "" when it has none."""

    text = item.get("text")
    if isinstance(text, str) and text.strip():
        return text.strip()

    props = item.get("properties")
    bag = props if isinstance(props, dict) else item
    for key in _TEXT_KEYS:
        value = bag.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    aliases = bag.get("aliases")
    if isinstance(aliases, list):
        for alias in aliases:
            if isinstance(alias, str) and alias.strip():
                return alias.strip()
    return ""


def path_text(names: list[str], rels: list[Any]) -> str:
    """Readable text for one expansion path."""

    pieces = [names[0]]
    for index, rel_type in enumerate(rels):
        next_name = names[index + 1] if index + 1 < len(names) else "?"
        connector = "which " if index > 0 else ""
        pieces.append(f"{connector}{rel_type} {next_name}")
    return " ".join(pieces)


def any_unvetted(nodes: list[Any]) -> bool:
    """True when any expansion node carries the unvetted marker."""

    return any(isinstance(node, dict) and bool(node.get("unvetted")) for node in nodes)


__all__ = [
    "RetrievalResultError",
    "any_unvetted",
    "item_id",
    "item_text",
    "make_item",
    "path_text",
]
