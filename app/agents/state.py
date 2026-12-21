"""Typed QueryState for the LangGraph agent pipeline.

Every node function returns a NEW state dict — never mutating in place.
This enables pure-function composition, deterministic replay, and
automatic checkpointing in the LangGraph runtime.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

#: A state transformer: takes a state dict, returns a NEW state dict.
StateTransform = Callable[[dict[str, Any]], dict[str, Any]]

# ---------------------------------------------------------------------------
# QueryState — the universal carry type for every agent node.
# Invariants:
#   - All fields are hashable (for dict-based checkpointing).
#   - No field is mutated in place; every handler returns a new dict.
# ---------------------------------------------------------------------------

QueryState = dict[str, Any]


#: Default keys for the QueryState dict, used by initial_state().
_QUERY_STATE_KEYS = [
    "query",
    "query_type",
    "retrieved_context",
    "specialist_outputs",
    "answer",
    "citations",
    "confidence",
    "agents_used",
    "reflection_loops",
    "self_reflection_triggered",
    "driver",
    "repository",
]


def initial_state(
    query: str,
    query_type: str,
    retrieved_context: list[dict[str, Any]] | None = None,
    driver: Any | None = None,
    repository: Any | None = None,
) -> QueryState:
    """Create the initial state for a new user query.

    `retrieved_context` is the caller's fused retrieval result. The agent
    pipeline does not retrieve on its own in this path, so an empty list
    here means the pipeline has no evidence to answer from.

    `driver` and `repository` are added so specialists can look up
    decision nodes and causal chains.
    """
    s: QueryState = {
        "query": query,
        "query_type": query_type,
        "retrieved_context": (
            list(retrieved_context) if retrieved_context is not None else None
        ),
        "specialist_outputs": {},
        "answer": None,
        "citations": [],
        "confidence": 0.0,
        "agents_used": [],
        "reflection_loops": 0,
        "self_reflection_triggered": False,
        "driver": driver,
        "repository": repository,
    }
    return s


def with_query(state: dict[str, Any], query: str) -> dict[str, Any]:
    """Return a new state with the query field updated."""
    s = dict(state)
    s["query"] = query
    return s


def with_query_type(state: dict[str, Any], qt: str) -> dict[str, Any]:
    """Return a new state with the query_type field updated."""
    s = dict(state)
    s["query_type"] = qt
    return s


def with_retrieved_context(
    state: dict[str, Any], context: list[dict[str, Any]]
) -> dict[str, Any]:  # noqa: E501
    """Return a new state with the retrieved_context replaced."""
    s = dict(state)
    s["retrieved_context"] = context
    return s


def with_specialist_output(
    state: dict[str, Any],
    specialist: str,
    output: dict[str, Any],
) -> dict[str, Any]:
    """Return a new state with a per-specialist output entry added/updated."""
    s = dict(state)
    outs = s.get("specialist_outputs", {})
    outs[specialist] = output
    s["specialist_outputs"] = outs
    return s


def with_answer(
    state: dict[str, Any], answer: str, citations: list[str]
) -> dict[str, Any]:  # noqa: E501
    """Return a new state with the final answer and its citations."""
    s = dict(state)
    s["answer"] = answer
    s["citations"] = citations
    return s


def with_confidence(state: dict[str, Any], confidence: float) -> dict[str, Any]:
    """Return a new state with the confidence score clamped to [0, 1]."""
    s = dict(state)
    s["confidence"] = max(0.0, min(1.0, confidence))
    return s


def with_agents_used(
    state: dict[str, Any], agents: list[str], add: bool = True
) -> dict[str, Any]:
    """Add or remove agent names from the agents_used list.

    The ``agent`` to add/remove is the single element passed in ``agents``
    (the list is expected to contain exactly one agent name).
    """
    s = dict(state)
    used = list(s.get("agents_used", []))
    agent = agents[0] if agents else ""
    if add and agent not in used:
        used.append(agent)
    elif not add and agent in used:
        used.remove(agent)
    s["agents_used"] = used
    return s


def increment_reflection_loops(state: dict[str, Any]) -> dict[str, Any]:
    """Return a new state with reflection_loops incremented by 1."""
    s = dict(state)
    s["reflection_loops"] = s.get("reflection_loops", 0) + 1
    return s


def set_self_reflection_triggered(
    state: dict[str, Any], triggered: bool = True
) -> dict[str, Any]:  # noqa: E501
    """Return a new state marking whether self-reflection found a gap."""
    s = dict(state)
    s["self_reflection_triggered"] = triggered
    return s


# ---------------------------------------------------------------------------
# Convenience: compose multiple state transformers.
# ---------------------------------------------------------------------------


def compose_state(*transforms: StateTransform) -> StateTransform:
    """Compose state transformers: apply them in order, returning the final state.

    Each transform is a function (state) -> state.
    """

    def composed(state: dict[str, Any]) -> dict[str, Any]:
        s = dict(state)
        for t in transforms:
            s = t(s)
        return s

    return composed
