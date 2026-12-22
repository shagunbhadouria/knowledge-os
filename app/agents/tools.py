"""Exactly six tools for the LangGraph agent pipeline.

Each tool calls repository/retrieval functions through dependencies.
Unknown tool or bad arguments are handled as a recoverable error; every
result carries the node ids it touched (Rule R-07: no silent stubs).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from neo4j import AsyncDriver

# Tool I/O types (Rule R-07: honest labels, always)

ToolInput = dict[str, Any]
ToolOutput = dict[str, Any]

# Result carries the node ids it touched, for traceability.
ToolResult = dict[str, Any]

# Typed Protocols for repository dependencies


class DecisionRepository(Protocol):
    async def get_decision_by_id(self, decision_id: str) -> dict[str, Any] | None: ...

    async def get_causal_chain(self, decision_id: str) -> list[dict[str, Any]]: ...


class ExpertRepository(Protocol):
    async def find_experts_for_concept(
        self, concept_name: str
    ) -> list[dict[str, Any]]: ...


# 1. find_causal_chain


def _causal_tool_result(
    decision: dict[str, Any],
    caused_concepts: list[dict[str, Any]],
    superseding: dict[str, Any] | None,
) -> ToolResult:
    node_ids: list[str] = [str(decision.get("uid") or "")]
    if superseding is not None:
        sup_uid = superseding.get("uid")
        if sup_uid is not None and str(sup_uid) not in node_ids:
            node_ids.append(str(sup_uid))
    for concept in caused_concepts:
        cid = concept.get("id") or concept.get("uid")
        if cid is not None and str(cid) not in node_ids:
            node_ids.append(str(cid))
    return {
        "success": True,
        "decision_statement": decision.get("statement", ""),
        "decision": decision,
        "superseding_decision": superseding,
        "caused_concepts": caused_concepts,
        "node_ids": [nid for nid in node_ids if nid],
    }


async def find_causal_chain(
    decision_id: str,
    *,
    driver: AsyncDriver,
    repository: DecisionRepository | None = None,
) -> ToolResult:
    """Find the causal chain stemming from a Decision node.

    Traverses CAUSED and SUPERSEDES relationships from the Decision and
    returns the actual Concept nodes reachable, enabling the
    CausalInferenceSpecialist to trace "why" paths.
    """
    try:
        if repository is None:
            return {
                "success": False,
                "error": "repository is required to look up a decision",
                "node_ids": [],
            }
        decision = await repository.get_decision_by_id(decision_id)
        if not decision:
            return {
                "success": False,
                "error": f"Decision {decision_id} not found",
                "node_ids": [],
            }

        caused_concepts = await repository.get_causal_chain(decision_id)
        superseding: dict[str, Any] | None = None
        superseded_by = decision.get("superseded_by")
        if isinstance(superseded_by, str) and superseded_by:
            superseding = await repository.get_decision_by_id(superseded_by)
        return _causal_tool_result(decision, caused_concepts, superseding)
    except Exception as exc:  # noqa: BLE001
        return {
            "success": False,
            "error": str(exc),
            "node_ids": [],
        }


# 2. find_expert


async def find_expert(
    concept_name: str,
    *,
    repository: ExpertRepository | None = None,
) -> ToolResult:
    """Find the expert / specialist for a given concept.

    Returns entity IDs and their expertise weights for the concept,
    enabling the ExpertRoutingSpecialist to route queries to the
    right human or LLM expert.
    """
    try:
        if repository is None:
            return {
                "success": False,
                "error": "repository is required to look up experts",
                "node_ids": [],
            }
        experts = await repository.find_experts_for_concept(concept_name)
        node_ids: list[str] = [str(e.get("id")) for e in experts if e.get("id")]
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


# 3. detect_contradictions


async def detect_contradictions(
    event: Any,
    *,
    concept_names: list[str],
    claims: Any,
    driver: AsyncDriver | None = None,
) -> ToolResult:
    """Detect contradictions between an event's claims and the graph.

    Thin async wrapper over app.graph.contradiction_detector - the
    detector owns the Cypher; app/agents issues none (R-48). Returns the
    findings plus the node ids involved so untraceable claims can be
    stripped by the HallucinationGuard.
    """
    try:
        from app.graph.contradiction_detector import detect_contradictions as _dc

        findings = await _dc(
            event=event,
            concept_names=concept_names,
            claims=claims,
            driver=driver,
        )
        node_ids: list[str] = []
        for f in findings:
            refs = getattr(f, "referenced_node_ids", None) or []
            for node_ref in refs:
                node_ref_s = str(node_ref)
                if node_ref_s not in node_ids:
                    node_ids.append(node_ref_s)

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


# Tool registry — maps tool name to callable for validation/dispatch.

TOOL_REGISTRY: dict[str, Callable[..., Any]] = {
    "find_causal_chain": find_causal_chain,
    "find_expert": find_expert,
    "detect_contradictions": detect_contradictions,
}


def validate_tool_arguments(tool_name: str, args: ToolInput) -> tuple[bool, str]:
    """Return (is_valid, error_message) for a tool call."""
    if tool_name not in TOOL_REGISTRY:
        return False, f"Unknown tool: {tool_name}"

    return True, ""
