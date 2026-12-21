"""Mixed-type slice of the graph for the Graph tab's "All" view.

A single-label view cannot draw edges: Concepts link to Sources and
Decisions, not to other Concepts. This module returns nodes of every
labelled type with a stable id, a readable name and the links between them,
so the view shows the real structure.

Contradiction nodes are left out on purpose: they have no natural key, so
the node ids the relationship query uses would not match them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.graph import repository
from app.shared.schemas import GraphNode, GraphNodesResponse

VIEW_LABELS: tuple[repository.NodeLabel, ...] = (
    "Concept",
    "Entity",
    "Decision",
    "Source",
    "Question",
)

# Same order as the coalesce in relationship_repository.list_all_relationships,
# so a node's id here always matches the ids on its links.
_ID_KEYS = ("name", "canonical_name", "external_id", "text", "uid")
_NAME_KEYS = ("name", "canonical_name", "statement", "content_preview", "text")
_NAME_MAX_CHARS = 80

# The property GET /graph/node/{id} must match for each label.
KEY_PROPERTY: dict[str, str] = {
    "Concept": "name",
    "Entity": "canonical_name",
    "Decision": "uid",
    "Source": "external_id",
    "Question": "text",
}


def _first(properties: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = properties.get(key)
        if value:
            return str(value)
    return ""


# Where a node's life starts, in order of preference: Concepts, Entities and
# Decisions carry valid_from; Sources and Questions only have their own date.
_START_KEYS = ("valid_from", "ingested_at", "asked_at")


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def valid_at(properties: dict[str, Any], at: datetime) -> bool:
    """True when the node existed and had not ended at time `at`."""

    start = next(
        (d for d in (_as_utc(properties.get(k)) for k in _START_KEYS) if d), None
    )
    end = _as_utc(properties.get("valid_until"))
    if start is not None and start > at:
        return False
    return end is None or end > at


def to_view_node(label: str, properties: dict[str, Any]) -> GraphNode | None:
    """Shape one node for the view, or None when it has no usable id."""

    node_id = _first(properties, _ID_KEYS)
    if not node_id:
        return None
    name = _first(properties, _NAME_KEYS)[:_NAME_MAX_CHARS] or node_id
    shaped = {**properties, "name": name, "key_property": KEY_PROPERTY[label]}
    return GraphNode(id=node_id, type=label, properties=shaped)


async def build_graph_view(
    limit_per_label: int, at: datetime | None = None
) -> tuple[list[GraphNode], int, list[dict[str, Any]]]:
    """Nodes of every viewable label, their total count and the links among them.

    With `at`, only nodes that were valid at that moment are returned, which is
    what lets the time slider show a reversed decision disappearing.
    """

    nodes: list[GraphNode] = []
    total = 0
    for label in VIEW_LABELS:
        if at is not None:
            # Fetch all nodes, then filter by `at` before limiting
            rows, count = await repository.list_nodes_by_label(label, limit=10000)
            filtered = [p for p in rows if valid_at(p, _as_utc(at) or at)]
            total += len(filtered)
            for properties in filtered[:limit_per_label]:
                node = to_view_node(label, properties)
                if node is not None:
                    nodes.append(node)
        else:
            rows, count = await repository.list_nodes_by_label(
                label, limit=limit_per_label
            )
            total += count
            for properties in rows:
                node = to_view_node(label, properties)
                if node is not None:
                    nodes.append(node)

    node_ids = {node.id for node in nodes}
    relationships = await repository.list_all_relationships()
    links = [
        rel
        for rel in relationships
        if rel["source"] in node_ids and rel["target"] in node_ids
    ]
    return nodes, total, links


async def graph_view_response(
    limit_per_label: int, at: datetime | None = None
) -> GraphNodesResponse:
    """The /graph/nodes response body for type=All."""

    nodes, total, links = await build_graph_view(limit_per_label, at)
    return GraphNodesResponse(
        nodes=nodes, total=total, links=links, relationships=links
    )
