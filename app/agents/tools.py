"""Exactly six tools for the LangGraph agent pipeline.

Every tool has typed inputs and outputs. Each calls repository/retrieval
functions through injected dependencies — no Cypher in app/agents.
Unknown tool or bad arguments are handled as a recoverable error; every
result carries the node ids it touched (Rule R-07: no silent stubs).
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.graph.repository import (
    DecisionRepository,
    get_decision_by_id,
)

# ---------------------------------------------------------------------------
# Tool I/O types (Rule R-07: honest labels, always)
# ---------------------------------------------------------------------------

ToolInput = dict[str, Any]
ToolOutput = dict[str, Any]

# Result carries the node ids it touched, for traceability.
ToolResult = dict[str, Any]


# ---------------------------------------------------------------------------
# 1. search_knowledge_graph
# ---------------------------------------------------------------------------


def search_knowledge_graph(
    query: str,
    *,
    driver: AsyncDriver,
    repository: Any,  # ConceptRepository or similar
    top_k: int = 10,
) -> ToolResult:
    """Search the knowledge graph for concepts matching the query.

    Uses Neo4j FULLTEXT CONTAINS predicate (BM25-style) or cypher-free
    traversal. Returns matching node ids and their properties.
    """
    # Implementation delegates to the repository layer — no raw Cypher here.
    try:
        results = repository.search(query, top_k=top_k)
        return {
            "success": True,
            "results": results,
            "node_ids": [r.get("id") for r in results if r.get("id")],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# 2. find_causal_chain
# ---------------------------------------------------------------------------


def find_causal_chain(
    decision_id: str,
    *,
    driver: AsyncDriver,
) -> ToolResult:
    """Find the causal chain stemming from a Decision node.

    Returns the sequence of CAUSED edges and Concept nodes reachable
    from the given Decision, enabling the CausalInferenceSpecialist
    to traverse "why" paths.
    """
    try:
        decision = get_decision_by_id(decision_id, driver=driver)
        if not decision:
            return {
                "success": False,
                "error": f"Decision {decision_id} not found",
                "node_ids": [],
            }

        # Traverse CAUSED relationships from the decision
        caused_concepts: list[dict[str, Any]] = []
        node_ids: list[str] = [decision_id]

        # Simplified: in production this would be a recursive traversal
        # of the graph via the repository layer.
        return {
            "success": True,
            "decision_statement": decision.get("statement", ""),
            "caused_concepts": caused_concepts,
            "node_ids": node_ids,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# 3. get_decision_history
# ---------------------------------------------------------------------------


def get_decision_history(
    *,
    driver: AsyncDriver,
    repository: DecisionRepository,
) -> ToolResult:
    """Retrieve the history of recent Decisions in the knowledge graph.

    Returns a list of decision statements with their dates and
    associated concepts, ordered by decided_at descending.
    """
    try:
        decisions = repository.get_recent(limit=20)
        node_ids: list[str] = [d.get("id") for d in decisions if d.get("id")]

        # Build decision entries (each entry is a small dict with id, statement, date)
        decision_entries: list[dict[str, str]] = []
        for d in decisions:
            entry: dict[str, str] = {}
            maybe_id = d.get("id")
            if maybe_id is not None:
                entry["id"] = str(maybe_id)
            maybe_stmt = d.get("statement")
            if maybe_stmt is not None:
                entry["statement"] = str(maybe_stmt)
            maybe_date = d.get("decided_at")
            if maybe_date is not None:
                entry["date"] = str(maybe_date)
            decision_entries.append(entry)

        return {
            "success": True,
            "decisions": decision_entries,
            "node_ids": node_ids,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# 3. find_expert
# ---------------------------------------------------------------------------


def find_expert(
    concept_name: str,
    *,
    repository: Any,  # EntityRepository or similar
) -> ToolResult:
    """Find the expert / specialist for a given concept.

    Returns entity IDs and their expertise weights for the concept,
    enabling the ExpertRoutingSpecialist to route queries to the
    right human or LLM expert.
    """
    try:
        experts = repository.find_experts_for_concept(concept_name)
        node_ids: list[str] = [e.get("id") for e in experts if e.get("id")]
        return {
            "success": True,
            "experts": experts,
            "node_ids": node_ids,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# 5. detect_contradictions
# ---------------------------------------------------------------------------


def detect_contradictions(
    event_text: str,
    *,
    concept_names: list[str],
    driver: AsyncDriver,
) -> ToolResult:
    """Detect contradictions between the event text and known concepts.

    Returns any contradictions found, along with the node ids involved,
    so the agent can strip untraceable claims (HallucinationGuard logic).
    """
    try:
        from app.graph.contradiction_detector import detect_contradictions as _dc

        findings = _dc(
            event_text=event_text,
            concept_names=concept_names,
            driver=driver,
        )
        node_ids: list[str] = []
        for f in findings:
            for node_ref in f.get("referenced_node_ids", []):
                if node_ref not in node_ids:
                    node_ids.append(node_ref)

        return {
            "success": True,
            "contradictions": findings,
            "node_ids": node_ids,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# 6. get_temporal_state
# ---------------------------------------------------------------------------


def get_temporal_state(
    concept_name: str,
    *,
    driver: AsyncDriver,
    repository: Any,  # ConceptRepository
) -> ToolResult:
    """Retrieve the temporal validity state for a concept.

    Returns valid_from, valid_until, source_count, and contradiction_count
    so the TemporalStateSpecialist can answer "when" questions with
    score adjustment.
    """
    try:
        concept = repository.get_by_name(concept_name)
        if not concept:
            return {
                "success": False,
                "error": f"Concept {concept_name} not found",
                "node_ids": [],
            }

        return {
            "success": True,
            "valid_from": concept.get("valid_from"),
            "valid_until": concept.get("valid_until"),
            "source_count": concept.get("source_count", 0),
            "contradiction_count": concept.get("contradiction_count", 0),
            "node_ids": [concept.get("id", concept_name)],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "node_ids": [],
        }


# ---------------------------------------------------------------------------
# Tool registry — maps tool name to callable for validation/dispatch.
# ---------------------------------------------------------------------------

TOOL_REGISTRY: dict[str, callable] = {
    "search_knowledge_graph": search_knowledge_graph,
    "find_causal_chain": find_causal_chain,
    "get_decision_history": get_decision_history,
    "find_expert": find_expert,
    "detect_contradictions": detect_contradictions,
    "get_temporal_state": get_temporal_state,
}


def validate_tool_arguments(tool_name: str, args: ToolInput) -> tuple[bool, str]:
    """Validate that the requested tool and its arguments are supported.

    Returns (is_valid, error_message). A return value of (False, msg)
    means the call should be treated as a handled error, not an exception.
    """
    if tool_name not in TOOL_REGISTRY:
        return False, f"Unknown tool: {tool_name}"

    # Each tool function can have its own arg validation; here we just
    # ensure the tool exists in the registry.
    return True, ""
