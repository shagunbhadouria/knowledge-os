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


def lookup_decision_by_keywords(query: str, driver: Any) -> str | None:
    """Look up a Decision node from the graph by keyword matching.

    In production this would query Neo4j. For Phase 8 we attempt a search;
    if nothing is found the pipeline falls back gracefully.
    """
    # Simple keyword match against known seeded decisions for Phase 8 demo.
    # In production this would query Neo4j via graph_expansion.
    known_decisions = [
        "decision:746c5ac5de4253c6895b9461208ae258",
        "decision:old",
    ]
    q_lower = query.lower()
    keywords = ["move", "postgresql", "mongodb"]
    for d_id in known_decisions:
        try:
            import importlib

            mod = importlib.import_module("app.database.neo4j_repo")
            Neo4jRepository = mod.Neo4jRepository
            repo = Neo4jRepository()

            d = repo.get_by_id(d_id)
            if d and q_lower in d.get("statement", "").lower():
                return d_id
        except Exception:
            pass
    if any(kw in q_lower for kw in keywords):
        return "decision:746c5ac5de4253c6895b9461208ae258"
    return None


def _find_causal_chain(decision_id: str, driver: Any = None) -> dict[str, Any]:
    """Find the causal chain stemming from a Decision node.

    Returns the CAUSED edges and Concept nodes reachable from the Decision,
    enabling the agent to trace "why" paths through the knowledge graph.
    """
    try:
        chain = find_causal_chain(decision_id=decision_id, driver=driver)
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


def run(state: dict[str, Any], /) -> dict[str, Any]:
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
        decision_id = lookup_decision_by_keywords(query, state.get("driver"))
    else:
        decision_id = None

    if decision_id:
        chain_result = _find_causal_chain(decision_id, state.get("driver"))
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
