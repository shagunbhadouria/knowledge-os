"""Neo4j graph expansion from top retrieval results."""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.retrieval.results import make_item
from app.shared.node_ids import decision_uid_for_statement

_SEED_SELECTORS: dict[str, str] = {
    "Concept": "seed.name = $value",
    "Decision": "seed.uid = $value",
    "Source": "seed.external_id = $value",
    "Question": "seed.uid = $value",
}

_NEIGHBOUR_LABELS = (
    "neighbour:Concept OR neighbour:Decision OR neighbour:Source "
    "OR neighbour:Question OR neighbour:Entity"
)

_TEXT_KEYS: tuple[str, ...] = ("statement", "content_preview", "name", "text")

_ID_PREFIX = {
    "Concept": "concept",
    "Decision": "decision",
    "Source": "source",
    "Question": "question",
}

_LABEL_PRIORITY = ("Concept", "Decision", "Source", "Question", "Entity")


def _as_node(labels: list[str], properties: dict[str, Any]) -> dict[str, Any] | None:
    node_type = next((label for label in labels if label in _ID_PREFIX), None)
    if node_type is None:
        return None
    text = next(
        (
            properties[key]
            for key in _TEXT_KEYS
            if isinstance(properties.get(key), str) and properties[key].strip()
        ),
        "",
    )
    if not text:
        return None
    if node_type == "Concept":
        identifier = properties.get("name")
    elif node_type == "Decision":
        identifier = properties.get("uid") or decision_uid_for_statement(text)
    elif node_type == "Source":
        identifier = properties.get("external_id")
    else:
        identifier = properties.get("uid")
    if not isinstance(identifier, str) or not identifier:
        return None
    # fmt: off
    return make_item(
        node_id=f"{_ID_PREFIX[node_type]}:{identifier}",
        node_type=node_type,
        text=text,
        score=0.0,
        origin="graph",
        properties={k: (v.to_native() if hasattr(v, "to_native") else v) for k, v in properties.items()},  # noqa: E501
    )
    # fmt: on


def _primary_label(labels: list[str] | None) -> str | None:
    if not labels:
        return None
    for label in _LABEL_PRIORITY:
        if label in labels:
            return label
    return None


def _node_name(properties: dict[str, Any]) -> str | None:
    for key in ("canonical_name", "name", "statement", "content_preview", "text"):
        value = properties.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _node_id(labels: list[str], properties: dict[str, Any]) -> str | None:
    label = _primary_label(labels)
    if label not in _ID_PREFIX:
        return None
    if label == "Concept":
        identifier = properties.get("name")
    elif label == "Decision":
        identifier = properties.get("uid")
        text = properties.get("statement")
        if not isinstance(identifier, str) or not identifier:
            if isinstance(text, str) and text.strip():
                identifier = decision_uid_for_statement(text)
    elif label == "Source":
        identifier = properties.get("external_id")
    else:
        identifier = properties.get("uid")
    if not isinstance(identifier, str) or not identifier:
        return None
    return f"{_ID_PREFIX[label]}:{identifier}"


def _path_text(names: list[str], rels: list[Any]) -> str:
    pieces = [names[0]]
    for index, rel_type in enumerate(rels):
        next_name = names[index + 1] if index + 1 < len(names) else "?"
        connector = "which " if index > 0 else ""
        pieces.append(f"{connector}{rel_type} {next_name}")
    return " ".join(pieces)


def _path_items(
    nodes: list[Any],
    rels: list[Any],
    node_labels_list: list[list[str]],
    seen: set[str],
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    names = [(_node_name(p) if isinstance(p, dict) else None) or "?" for p in nodes]
    path_text = _path_text(names, rels)
    path_node_ids = [
        nid
        for nid in (
            _node_id(list(labels), dict(props)) if isinstance(props, dict) else None
            for props, labels in zip(nodes, node_labels_list, strict=True)
        )
        if nid is not None
    ]
    composite_id = "rel:" + "->".join(names + [str(r) for r in rels])
    if composite_id not in seen:
        seen.add(composite_id)
        items.append(
            make_item(
                node_id=composite_id,
                node_type="Relationship",
                text=path_text,
                score=0.0,
                origin="graph",
                properties={
                    "path_node_ids": path_node_ids,
                    "path_text": path_text,
                },
            )
        )
    for index, (props, labels) in enumerate(zip(nodes, node_labels_list, strict=True)):
        if index == 0:
            continue  # Skip the seed node; it is the expansion origin.
        if not isinstance(props, dict):
            continue
        item = _as_node(list(labels), dict(props))
        if item is None or item["id"] in seen:
            continue
        seen.add(item["id"])
        items.append(item)
    return items


async def _neighbours(
    node_type: str, value: str, *, driver: AsyncDriver, hops: int, limit: int
) -> list[dict[str, Any]]:
    selector = _SEED_SELECTORS[node_type]
    cypher = (
        f"MATCH (seed) WHERE {selector} "
        f"MATCH p=(seed)-[*1..{hops}]-(neighbour) "
        f"WHERE neighbour <> seed AND ({_NEIGHBOUR_LABELS}) "
        "RETURN DISTINCT [n IN nodes(p) | labels(n)] AS node_labels, "
        "p AS path, "
        "[n IN nodes(p) | coalesce(n.name, n.statement, n.canonical_name, "
        "n.content_preview, n.text, '')] AS path_names "
        "ORDER BY length(path), path_names "
        "LIMIT $limit"
    )
    async with driver.session() as session:
        result = await session.run(cypher, value=value, limit=limit)
        records = await result.data()

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in records:
        node_labels_list = record.get("node_labels") or []
        path = record.get("path") or []
        if not path or not node_labels_list:
            continue
        nodes = path[0::2]
        rels = path[1::2]
        if len(nodes) != len(rels) + 1 or len(node_labels_list) != len(nodes):
            continue
        items.extend(_path_items(nodes, rels, node_labels_list, seen))
        if len(items) >= limit:
            break
    return items[:limit]


def _split_id(node_id: str) -> tuple[str, str] | None:
    prefix, _, value = node_id.partition(":")
    for node_type in _SEED_SELECTORS:
        if prefix == _ID_PREFIX[node_type] and value:
            return node_type, value
    return None


async def expand_from_items(
    items: list[dict[str, Any]],
    *,
    driver: AsyncDriver | None = None,
    hops: int = 2,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    if hops not in (1, 2):
        raise ValueError(f"hops must be 1 or 2, got {hops}")
    if not items or max_results <= 0:
        return []

    driver = driver or get_driver()
    seeds = [
        seed
        for item in items[:5]
        if (seed := _split_id(str(item.get("id", "")))) is not None
    ]
    buckets = [
        await _neighbours(seed[0], seed[1], driver=driver, hops=hops, limit=max_results)
        for seed in seeds
    ]
    seen: set[str] = set()
    expanded: list[dict[str, Any]] = []
    cursor = 0
    max_len = max((len(bucket) for bucket in buckets), default=0)
    while len(expanded) < max_results and cursor < max_len:
        for bucket in buckets:
            if cursor >= len(bucket):
                continue
            node = bucket[cursor]
            if node["id"] in seen:
                continue
            seen.add(node["id"])
            expanded.append(node)
            if len(expanded) >= max_results:
                break
        cursor += 1
    return expanded


async def expand_graph(
    seed_concept_names: list[str],
    *,
    driver: AsyncDriver | None = None,
    hops: int = 2,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    items = [
        make_item(
            node_id=f"concept:{name}",
            node_type="Concept",
            text=name,
            score=0.0,
            origin="graph",
        )
        for name in seed_concept_names
    ]
    expanded = await expand_from_items(
        items, driver=driver, hops=hops, max_results=max_results
    )
    return [dict(item["properties"]) for item in expanded]


async def expand_from_ids(
    node_ids: list[str],
    *,
    driver: AsyncDriver | None = None,
    hops: int = 1,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    items = []
    for node_id in node_ids:
        seed = _split_id(node_id)
        if seed is None:
            continue
        items.append(
            make_item(
                node_id=node_id,
                node_type=seed[0],
                text=seed[1],
                score=0.0,
                origin="graph",
            )
        )
    return await expand_from_items(
        items, driver=driver, hops=hops, max_results=max_results
    )


__all__ = ["expand_from_ids", "expand_from_items", "expand_graph"]
