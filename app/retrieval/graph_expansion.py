"""Neo4j graph expansion from top retrieval results.

Rule R-54: parameterised Cypher only; the only interpolated value is a
validated hop count, which is query structure rather than data. Node
identity is uid (Neo4j 4.4 compat).

Phase 7 contract: top N retrieval results (by RRF) -> 1-2 hop expansion.
Expansion starts from the result's own node (Concept, Decision, Source or
Question) and reaches any retrieval-relevant neighbour, so a Concept brings
back the Decision that caused it. It used to start from Concept names only
and return Concept neighbours only, which hid every Decision.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.retrieval.results import make_item
from app.shared.node_ids import decision_uid_for_statement

#: How to find the seed node of a retrieval result, by its id prefix.
_SEED_SELECTORS: dict[str, str] = {
    "Concept": "seed.name = $value",
    "Decision": "seed.uid = $value",
    "Source": "seed.external_id = $value",
    "Question": "seed.uid = $value",
}

#: Node labels worth returning. Entity is excluded: an author name is not
#: answer evidence and would only add noise to the fused results.
_NEIGHBOUR_LABELS = (
    "neighbour:Concept OR neighbour:Decision OR neighbour:Source OR neighbour:Question"
)

_TEXT_KEYS: tuple[str, ...] = ("statement", "content_preview", "name", "text")

#: id prefix per label, matching the ids BM25 returns.
_ID_PREFIX = {
    "Concept": "concept",
    "Decision": "decision",
    "Source": "source",
    "Question": "question",
}


def _as_node(labels: list[str], properties: dict[str, Any]) -> dict[str, Any] | None:
    """One typed retrieval item from a raw Neo4j neighbour, or None."""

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

    return make_item(
        node_id=f"{_ID_PREFIX[node_type]}:{identifier}",
        node_type=node_type,
        text=text,
        score=0.0,
        origin="graph",
        properties=properties,
    )


async def _neighbours(
    node_type: str, value: str, *, driver: AsyncDriver, hops: int, limit: int
) -> list[dict[str, Any]]:
    """Every retrieval-relevant node within `hops` of one seed node."""

    selector = _SEED_SELECTORS[node_type]
    cypher = (
        f"MATCH (seed) WHERE {selector} "
        f"MATCH (seed)-[*1..{hops}]-(neighbour) "
        f"WHERE neighbour <> seed AND ({_NEIGHBOUR_LABELS}) "
        "RETURN DISTINCT neighbour AS node, labels(neighbour) AS labels "
        "LIMIT $limit"
    )
    async with driver.session() as session:
        result = await session.run(cypher, value=value, limit=limit)
        records = await result.data()

    nodes: list[dict[str, Any]] = []
    for record in records:
        node = _as_node(list(record["labels"]), dict(record["node"]))
        if node is not None:
            nodes.append(node)
    return nodes


def _split_id(node_id: str) -> tuple[str, str] | None:
    """('Concept', 'MongoDB') from 'concept:MongoDB'; None when unknown."""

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
    """1-2 hop neighbours of the top results, in the shared item shape."""

    if hops not in (1, 2):
        raise ValueError(f"hops must be 1 or 2, got {hops}")
    if not items or max_results <= 0:
        return []

    driver = driver or get_driver()
    seen: set[str] = set()
    expanded: list[dict[str, Any]] = []
    for item in items[:5]:
        seed = _split_id(str(item.get("id", "")))
        if seed is None:
            continue
        for node in await _neighbours(
            seed[0], seed[1], driver=driver, hops=hops, limit=max_results
        ):
            if node["id"] in seen:
                continue
            seen.add(node["id"])
            expanded.append(node)
            if len(expanded) >= max_results:
                return expanded
    return expanded


async def expand_graph(
    seed_concept_names: list[str],
    *,
    driver: AsyncDriver | None = None,
    hops: int = 2,
    max_results: int = 50,
) -> list[dict[str, Any]]:
    """Raw neighbours of the named Concepts: Concepts, Decisions, Sources.

    Kept for callers that work with Concept names rather than retrieval
    items; `expand_from_items` is the pipeline entry point.
    """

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
    """Same as `expand_from_items`, for callers that hold retrieval ids."""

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
