"""Causal Inference Specialist for CAUSAL queries.

Handles "why" questions (Why did we move to MongoDB? What caused the outage?).
Uses the find_causal_chain tool to traverse CAUSED edges from Decision nodes,
enabling the agent to trace causal paths through the knowledge graph.
"""

from __future__ import annotations

from typing import Any

from app.agents.tools import find_causal_chain

# ---------------------------------------------------------------------------
# Helper: find causal chain from a Decision
# ---------------------------------------------------------------------------

NO_DECISION_KEYWORDS_ERROR = "No decision-related keywords found"


def decision_keywords_found(query_lower: str) -> bool:
    """Check if the query contains decision-related keywords."""
    keywords = ["why", "cause", "reason", "led to", "triggered"]
    return any(kw in query_lower for kw in keywords)


async def lookup_decision_by_keywords(query: str, driver: Any = None) -> str | None:
    """Look up a Decision node from the graph by keyword matching.

    Searches real Decision nodes in Neo4j. Returns the decision's uid,
    or None when no decision matches or no driver is available.
    """
    if driver is None:
        try:
            from app.database.neo4j import get_driver

            driver = get_driver()
        except Exception:  # noqa: BLE001
            return None
    if driver is None:
        return None

    q_lower = query.lower()
    tokens = [t for t in q_lower.split() if len(t) >= 3]
    try:
        async with driver.session() as session:
            result = await session.run(
                "MATCH (d:Decision) "
                "RETURN d.uid AS uid, d.statement AS statement "
                "ORDER BY d.decided_at DESC"
            )
            rows = await result.data()
    except Exception:  # noqa: BLE001
        from app.shared.logger import get_logger

        get_logger(__name__).warning(
            "lookup_decision_by_keywords.failed", exc_info=True
        )
        return None

    for row in rows:
        statement = str(row.get("statement") or "").lower()
        uid = row.get("uid")
        if uid is None:
            continue
        if q_lower in statement or any(tok in statement for tok in tokens):
            return str(uid)
    return None


async def _find_causal_chain(
    decision_id: str, driver: Any = None, repository: Any = None
) -> dict[str, Any]:
    """Find the causal chain stemming from a Decision node.

    Returns the CAUSED edges and Concept nodes reachable from the Decision,
    enabling the agent to trace "why" paths through the knowledge graph.
    """
    try:
        chain = await find_causal_chain(
            decision_id=decision_id, driver=driver, repository=repository
        )
        if chain.get("success", False):
            return {
                "success": True,
                "causal_path": chain.get("caused_concepts", []),
                "decision_statement": chain.get("decision_statement", ""),
                "node_ids": chain.get("node_ids", []),
            }
        return {
            "success": False,
            "error": chain.get("error", "Unknown error finding causal chain"),
            "node_ids": [],
        }
    except Exception:  # noqa: BLE001
        return {
            "success": False,
            "error": "Exception finding causal chain",
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# Specialist runner entry point
# ---------------------------------------------------------------------------


async def run(state: dict[str, Any], /) -> dict[str, Any]:
    """Entry point for the CausalInferenceSpecialist.

    For CAUSAL queries ("why did we move to MongoDB?"):
      1. Find Decision nodes relevant to the query
      2. Traverse CAUSED edges from those Decisions
      3. Return the causal path and concepts
    """
    state = dict(state)
    query = state.get("query", "")
    qt = state.get("query_type", "")

    if qt != "CAUSAL":
        return {
            "specialist": "CausalInferenceSpecialist",
            "mode": "not_causal",
            "results": [],
            "error": "Query type is not CAUSAL",
        }

    q_lower = query.lower()
    # Try to find a Decision related to the query using keyword matching
    if decision_keywords_found(q_lower):
        decision_id = await lookup_decision_by_keywords(query, state.get("driver"))
    else:
        decision_id = None

    repository = state.get("repository")

    if decision_id:
        chain_result = await _find_causal_chain(
            decision_id, state.get("driver"), repository
        )
        output = {
            "specialist": "CausalInferenceSpecialist",
            "mode": "causal_traversal",
            "results": chain_result,
        }
    else:
        output = {
            "specialist": "CausalInferenceSpecialist",
            "mode": "no_decision_found",
            "results": {"success": False, "error": NO_DECISION_KEYWORDS_ERROR},
        }

    return output
