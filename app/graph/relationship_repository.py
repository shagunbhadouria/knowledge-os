"""Neo4j relationship and expert read queries."""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.graph.label_registry import NodeLabel
from app.shared.constants import GAP_ASK_COUNT_THRESHOLD
from app.shared.timestamps import utc_iso


async def list_experts_for_concept(
    concept: str, *, driver: AsyncDriver | None = None
) -> list[dict[str, Any]] | None:
    """Entities with an EXPERTISE_IN relationship to *concept*, highest
    contribution_score first - backs GET /experts/{concept} (Phase 9).

    Returns None when no Concept node has that name, which the route maps
    to NotFoundError; an existing concept with no contributors is an empty
    list, not None. Both queries are value-parameterised (R-54).
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        concept_check = await session.run(
            "MATCH (c:Concept) WHERE toLower(c.name) = toLower($name) "
            "RETURN count(c) AS exists",
            name=concept,
        )
        concept_record = await concept_check.single()
        if not concept_record or concept_record["exists"] == 0:
            return None

        result = await session.run(
            "MATCH (e:Entity)-[r:EXPERTISE_IN]->(c:Concept) "
            "WHERE toLower(c.name) = toLower($name) "
            "MATCH (e)-[:ALIAS_OF*0..5]->(root:Entity) "
            "WHERE NOT (root)-[:ALIAS_OF]->() "
            "RETURN root.canonical_name AS entity_name, "
            "       sum(r.contribution_score) AS contribution_score, "
            "       sum(coalesce(r.contribution_count, 0)) AS contribution_count, "
            "       max(CASE WHEN coalesce(c.unvetted, false) "
            "                OR coalesce(e.unvetted, false) "
            "                OR coalesce(root.unvetted, false) "
            "                THEN 1 ELSE 0 END) AS unvetted "
            "ORDER BY contribution_score DESC",
            name=concept,
        )
        rows: list[dict[str, Any]] = await result.data()

    return rows


async def get_node_relationships(
    label: NodeLabel,
    key_property: str,
    key_value: str,
    *,
    driver: AsyncDriver | None = None,
) -> list[dict[str, Any]]:
    """Every relationship attached to one node, in either direction.

    Backs GET /graph/node/{id}'s `relationships` field, which used to be
    returned as an empty list on every call. Generic on purpose: it does
    not hardcode the relationship types, so CAUSED, DECIDED,
    EXPERTISE_IN, MENTIONED_IN, CONTRADICTS and ALIAS_OF all surface
    without a change here. `label` is the closed NodeLabel Literal and
    `key_property` is allowlisted by the caller's route, same guarantee
    as get_node_by_label_and_key above.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            f"MATCH (n:{label} {{{key_property}: $key_value}})-[r]-(m) "
            "RETURN type(r) AS type, startNode(r) = n AS outgoing, "
            "labels(m)[0] AS node_type, "
            "coalesce(m.name, m.canonical_name, m.external_id, m.text, "
            "toString(id(m))) AS node_id "
            "ORDER BY type, node_id",
            key_value=key_value,
        )
        records = await result.data()

    return [
        {
            "type": r["type"],
            "direction": "outgoing" if r["outgoing"] else "incoming",
            "node_type": r["node_type"],
            "node_id": str(r["node_id"]),
        }
        for r in records
    ]


async def get_node_support_facts(
    label: NodeLabel,
    key_property: str,
    key_value: str,
    *,
    driver: AsyncDriver | None = None,
) -> dict[str, Any]:
    """Sources and contradictions within two hops of one node.

    Backs GET /graph/node/{id}'s `sources` and
    `confidence_breakdown` fields, which used to be empty. Returns
    source_ids (Source.external_id, or url, or the internal id as a last
    resort), the newest Source.ingested_at among them, and the number of
    distinct Contradiction nodes reachable from the node. Both queries
    are value-parameterised (R-54) and use the same closed label plus
    allowlisted property the caller already validated.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        sources_result = await session.run(
            f"MATCH (n:{label} {{{key_property}: $key_value}})-[*0..2]-(s:Source) "
            "RETURN DISTINCT coalesce(s.external_id, s.url, toString(id(s))) "
            "AS source_id, s.ingested_at AS ingested_at",
            key_value=key_value,
        )
        source_rows = await sources_result.data()

        contradiction_result = await session.run(
            f"MATCH (n:{label} {{{key_property}: $key_value}})"
            "-[*1..2]-(c:Contradiction) "
            "RETURN count(DISTINCT c) AS c",
            key_value=key_value,
        )
        contradiction_record = await contradiction_result.single()

    ingested = [
        row["ingested_at"].to_native()
        for row in source_rows
        if row["ingested_at"] is not None
    ]
    return {
        "source_ids": [str(row["source_id"]) for row in source_rows],
        "latest_source_ingested_at": max(ingested) if ingested else None,
        "contradiction_count": int(contradiction_record["c"])
        if contradiction_record
        else 0,
    }


async def list_all_relationships(
    *, driver: AsyncDriver | None = None
) -> list[dict[str, Any]]:
    """Every directed relationship in the graph as {source, target, type}.

    Backs the graph view's edge drawing: node ids are the natural keys
    (Concept.name, Entity.canonical_name, Source.external_id, etc.) so
    they line up with the `id` field GET /graph/nodes already returns.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (a)-[r]->(b) "
            "RETURN DISTINCT "
            "  coalesce(a.name, a.canonical_name, a.external_id, "
            "           a.text, a.uid, toString(id(a))) AS source, "
            "  coalesce(b.name, b.canonical_name, b.external_id, "
            "           b.text, b.uid, toString(id(b))) AS target, "
            "  type(r) AS type "
            "ORDER BY source, target, type"
        )
        records = await result.data()
        alias_result = await session.run(
            "MATCH (alias:Entity)-[:ALIAS_OF*1..5]->(root:Entity) "
            "WHERE NOT (root)-[:ALIAS_OF]->() "
            "RETURN alias.canonical_name AS alias, root.canonical_name AS root"
        )
        alias_rows = await alias_result.data()

    relationships = [
        {
            "source": str(r["source"]),
            "target": str(r["target"]),
            "type": str(r["type"]),
        }
        for r in records
    ]
    alias_map = {str(r["alias"]): str(r["root"]) for r in alias_rows}
    return collapse_alias_relationships(relationships, alias_map)


def collapse_alias_relationships(
    relationships: list[dict[str, Any]], alias_map: dict[str, str]
) -> list[dict[str, Any]]:
    """Attach alias edges to the canonical Entity and drop alias-only edges."""
    collapsed: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for rel in relationships:
        source = alias_map.get(str(rel["source"]), str(rel["source"]))
        target = alias_map.get(str(rel["target"]), str(rel["target"]))
        rel_type = str(rel["type"])
        if source == target and rel_type == "ALIAS_OF":
            continue
        key = (source, target, rel_type)
        if key in seen:
            continue
        seen.add(key)
        collapsed.append({**rel, "source": source, "target": target})
    return collapsed


async def list_unanswered_questions(
    limit: int,
    *,
    driver: AsyncDriver | None = None,
) -> list[dict[str, Any]]:
    """List Question nodes with answered=false and ask_count > GAP_ASK_COUNT_THRESHOLD,
    ordered by ask_count desc, limited by *limit*.

    Backs GET /gaps (Phase 9).
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (q:Question) WHERE q.answered = false AND q.ask_count > $threshold "
            "RETURN q.text AS text, q.asked_by AS asked_by, q.asked_at AS asked_at, "
            "q.ask_count AS ask_count ORDER BY q.ask_count DESC SKIP 0 LIMIT $limit",
            threshold=GAP_ASK_COUNT_THRESHOLD,
            limit=limit,
        )
        records = await result.data()

    return [
        {
            "text": r["text"],
            "asked_by": r["asked_by"],
            "asked_at": utc_iso(r["asked_at"]),
            "ask_count": r["ask_count"],
        }
        for r in records
    ]
