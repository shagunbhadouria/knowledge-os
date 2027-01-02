"""Graph Traversal Specialist for TEMPORAL and EXPERTISE queries.

Routes TEMPORAL queries (when/since when) and EXPERTISE queries
(who is the expert) to graph traversal logic. Does NOT create a 4th
specialist — TEMPORAL and EXPERTISE both use the GraphTraversalSpecialist
with different query modes. EXPERTISE queries now use the find_expert tool
for concrete entity lookups rather than being a separate specialist.

Blueprint 8.1: TEMPORAL and EXPERTISE are handled by this single specialist,
replacing what would have been a 4th specialist (rejected as scope creep).
"""

from __future__ import annotations

from typing import Any

from app.agents.expertise import (
    expert_answer,
    expert_concept,
    expert_evidence,
    rank_experts,
)
from app.agents.tools import ExpertRepository, find_expert

# ---------------------------------------------------------------------------
# Helper: traverse the graph for temporal/expertise queries
# ---------------------------------------------------------------------------


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "to_native"):
        return str(value.to_native().isoformat())
    return str(value)


def _temporal_result(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("name"),
        "text": row.get("name"),
        "valid_from": _iso(row.get("valid_from")),
        "valid_until": _iso(row.get("valid_until")),
        "source_count": row.get("source_count", 0),
        "unvetted": bool(row.get("unvetted", False)),
    }


async def _traverse_temporal(
    query: str,
    driver: Any = None,
) -> dict[str, Any]:
    """Return concepts with their temporal validity windows."""

    results: list[dict[str, Any]] = []
    if driver is None:
        try:
            from app.database.neo4j import get_driver

            driver = get_driver()
        except Exception:  # noqa: BLE001
            driver = None
    if driver is not None:
        try:
            async with driver.session() as session:
                result = await session.run(
                    "MATCH (c:Concept) "
                    "RETURN c.name AS name, c.valid_from AS valid_from, "
                    "       c.valid_until AS valid_until, "
                    "       c.source_count AS source_count, c.unvetted AS unvetted "
                    "ORDER BY c.valid_from"
                )
                rows = await result.data()
            results = [_temporal_result(row) for row in rows]
        except Exception:  # noqa: BLE001
            from app.shared.logger import get_logger

            get_logger(__name__).warning("traverse_temporal.failed", exc_info=True)
            results = []
    return {
        "success": True,
        "temporal_results": results,
        "mode": "temporal_traversal",
    }


def _expert_concept(query: str) -> str | None:
    return expert_concept(query)


async def _experts_from_neo4j(concept_name: str, driver: Any) -> list[dict[str, Any]]:
    try:
        async with driver.session() as session:
            result = await session.run(
                "MATCH (e:Entity)-[r:EXPERTISE_IN]->(c:Concept) "
                "WHERE toLower(c.name) = toLower($name) "
                "MATCH (e)-[:ALIAS_OF*0..5]->(root:Entity) "
                "WHERE NOT (root)-[:ALIAS_OF]->() "
                "RETURN root.canonical_name AS entity_name, "
                "       sum(r.contribution_score) AS contribution_score, "
                "       sum(coalesce(r.contribution_count, 0)) "
                "           AS contribution_count, "
                "       max(CASE WHEN coalesce(c.unvetted, false) "
                "                OR coalesce(e.unvetted, false) "
                "                OR coalesce(root.unvetted, false) "
                "                THEN 1 ELSE 0 END) AS unvetted "
                "ORDER BY contribution_score DESC",
                name=concept_name,
            )
            rows = await result.data()
        return [dict(row) for row in rows]
    except Exception:  # noqa: BLE001
        return []


async def _traverse_expertise(
    query: str,
    driver: Any = None,
    repository: ExpertRepository | None = None,
) -> dict[str, Any]:
    """Find ranked experts for the concept named in an expertise question."""

    concept_name = _expert_concept(query)
    rows: list[dict[str, Any]] = []
    if concept_name:
        expert_result = await find_expert(
            concept_name=concept_name, repository=repository
        )
        if expert_result.get("success", False):
            rows = list(expert_result.get("experts", []))
        if not rows:
            if driver is None:
                try:
                    from app.database.neo4j import get_driver

                    driver = get_driver()
                except Exception:  # noqa: BLE001
                    driver = None
            if driver is not None:
                rows = await _experts_from_neo4j(concept_name, driver)
    evidence = expert_evidence(rank_experts(rows), concept_name or "")
    return {
        "success": True,
        "expert_results": evidence,
        "evidence": evidence,
        "answer": expert_answer(evidence, concept_name),
        "citations": [str(item["id"]) for item in evidence],
        "mode": "expertise_traversal",
    }


# ---------------------------------------------------------------------------
# Specialist runner entry point
# ---------------------------------------------------------------------------


async def run(state: dict[str, Any], /) -> dict[str, Any]:
    """Entry point for the GraphTraversalSpecialist.

    Examines the query and query_type to determine the traversal mode.
    TEMPORAL queries -> _traverse_temporal
    EXPERTISE queries -> _traverse_expertise
    Does NOT create a 4th specialist — TEMPORAL and EXPERTISE both use
    the GraphTraversalSpecialist with different query modes.

    Blueprint 8.1: This replaces what would have been a 4th specialist
    (rejected as scope creep). TEMPORAL and EXPERTISE queries are handled
    by this single specialist.
    """
    state = dict(state)
    query = state.get("query", "")
    qt = state.get("query_type", "")

    # Determine the mode based on query type and content
    if qt == "TEMPORAL" or _is_temporal_query(query):
        result = await _traverse_temporal(query, state.get("driver"))
    elif qt == "EXPERTISE" or _is_expertise_query(query):
        result = await _traverse_expertise(
            query, state.get("driver"), state.get("repository")
        )
    else:
        # Default: general graph traversal
        result = await _traverse_temporal(query, state.get("driver"))

    # Attach the specialist name and mode to the state
    output = {
        "specialist": "GraphTraversalSpecialist",
        "mode": result.get("mode", "general"),
        "results": result.get("temporal_results", result.get("expert_results", [])),
    }
    for key in ("answer", "citations", "evidence"):
        if key in result:
            output[key] = result[key]

    return output


def _is_temporal_query(query: str) -> bool:
    """Heuristic: check if the query is a temporal 'when' question."""
    q_lower = query.lower().strip()
    temporal_starters = ["when", "since when", "over time", "historically"]
    return any(q_lower.startswith(s) for s in temporal_starters)


def _is_expertise_query(query: str) -> bool:
    """Heuristic: check if the query is asking for expert/specialist info."""
    q_lower = query.lower().strip()
    expertise_starters = ["who is the expert", "who is a specialist", "who knows"]
    return any(s in q_lower for s in expertise_starters)
