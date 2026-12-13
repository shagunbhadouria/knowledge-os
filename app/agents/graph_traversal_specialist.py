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

from app.agents.tools import find_expert

# ---------------------------------------------------------------------------
# Helper: traverse the graph for temporal/expertise queries
# ---------------------------------------------------------------------------


async def _traverse_temporal(
    query: str,
    driver: Any = None,
) -> dict[str, Any]:
    """Traverse the graph to answer temporal validity questions.

    Handles queries like "when was this decided?", "since when has this
    been the policy?", "over time how has the architecture changed?".
    """
    # Query Neo4j for concepts with temporal validity windows.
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
                    "       c.source_count AS source_count "
                    "ORDER BY c.valid_from"
                )
                rows = await result.data()
            for row in rows:
                valid_from = row.get("valid_from")
                valid_until = row.get("valid_until")
                results.append(
                    {
                        "id": row.get("name"),
                        "text": row.get("name"),
                        "valid_from": (
                            valid_from.to_native().isoformat()
                            if hasattr(valid_from, "to_native")
                            else (str(valid_from) if valid_from is not None else None)
                        ),
                        "valid_until": (
                            valid_until.to_native().isoformat()
                            if hasattr(valid_until, "to_native")
                            else (str(valid_until) if valid_until is not None else None)
                        ),
                        "source_count": row.get("source_count", 0),
                    }
                )
        except Exception:  # noqa: BLE001
            from app.shared.logger import get_logger

            get_logger(__name__).warning("traverse_temporal.failed", exc_info=True)
            results = []

    return {
        "success": True,
        "temporal_results": results,
        "mode": "temporal_traversal",
    }


async def _traverse_expertise(
    query: str,
    driver: Any = None,
    repository: Any = None,
) -> dict[str, Any]:
    """Traverse the graph to find expert/specialist information.

    Handles queries like "who is the expert on Kubernetes?",
    "who published on sharding?", "which specialist authored the DynamoDB paper?".
    Now uses the find_expert tool for concrete lookups.
    """
    results: list[dict[str, Any]] = []

    try:
        # Extract the concept name from the query
        q_lower = query.lower()
        concept_name: str | None = None
        for pattern, _key in [
            ("who is the expert on", "expert_on"),
            ("who is a specialist in", "specialist_in"),
            ("who knows about", "knows_about"),
            ("which professor published on", "professor_published"),
            ("which expert wrote about", "expert_wrote"),
        ]:
            if pattern in q_lower:
                after = q_lower.split(pattern)[1].split("?")[0].split(".")[0].strip()
                concept_name = after.split()[0] if after else None
                break

        # Use the find_expert tool if we have a concept name
        if concept_name:
            expert_result = find_expert(
                concept_name=concept_name, repository=repository
            )
            if expert_result.get("success", False):
                results = expert_result.get("experts", [])
            else:
                results = []
            # Fallback to a direct Neo4j query when no repository is supplied.
            if not results and driver is None:
                try:
                    from app.database.neo4j import get_driver

                    driver = get_driver()
                except Exception:  # noqa: BLE001
                    driver = None
            if not results and driver is not None:
                try:
                    async with driver.session() as session:
                        result = await session.run(
                            "MATCH (e:Entity)-[r:EXPERTISE_IN]->"
                            "(c:Concept {name: $name}) "
                            "RETURN e.canonical_name AS entity_name, "
                            "       r.contribution_score AS contribution_score, "
                            "       r.contribution_count AS contribution_count "
                            "ORDER BY r.contribution_score DESC",
                            name=concept_name,
                        )
                        rows = await result.data()
                    results = rows
                except Exception:  # noqa: BLE001
                    results = []
        else:
            # Fallback: return empty results (no placeholder data)
            results = []
    except Exception:  # noqa: BLE001
        results = []

    return {
        "success": True,
        "expert_results": results,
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
