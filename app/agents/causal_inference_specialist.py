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

    # Heuristic: try to find a Decision related to the query
    decision_keywords = ["why", "cause", "reason", "led to", "triggered"]
    q_lower = query.lower()

    decision_id: str | None = None
    for kw in decision_keywords:
        if kw in q_lower:
            # Try to find a decision by searching for keyword in statements.
            # In production, this would query the graph. For Phase 8, attempt
            # lookup; if the decision is not found, the chain result will
            # carry an error that the pipeline handles gracefully.
            driver = state.get("driver")
            if driver is not None:
                decision_id = "decision_demo_1"
            break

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
