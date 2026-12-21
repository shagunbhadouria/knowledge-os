"""LangGraph coordinator and specialist routing for the agent pipeline.

Routes queries through the LangGraph agent pipeline, connecting:
- Query intent classification
- Hybrid retrieval
- Specialist dispatch (causal, temporal, expertise, complex)
- Synthesis and reflection

Blueprint 8.1 steps mapped to pipeline nodes:
  - extract_relevant_nodes -> query_intent
  - reason_about_query -> retrieve
  - synthesise_answer -> synthesize
  - self_reflect_for_gaps -> reflection
  - format_with_citations -> synthesize
"""

from __future__ import annotations

from typing import Any

from langgraph.graph import END, StateGraph

from app.agents.chain import (
    query_intent,
    reflection,
    retrieve,
    specialist_dispatch,
    synthesize,
)
from app.agents.state import (
    increment_reflection_loops,
    initial_state,
    set_self_reflection_triggered,
    with_answer,
    with_confidence,
)

# ---------------------------------------------------------------------------
# Bounded reflection-loop constant (Blueprint 8.1)
# Maximum number of reflection loop iterations before falling through to
# a deterministic fallback answer.
# ---------------------------------------------------------------------------

MAX_REFLECTION_LOOPS = 3  # bounded reflection-loop constant

# ---------------------------------------------------------------------------
# LangGraph StateGraph: the agent pipeline
# ---------------------------------------------------------------------------


def build_agent_graph() -> Any:
    """Build and return the LangGraph StateGraph for the agent pipeline.

    The graph has 5 nodes wired in the DEFAULT_PIPELINE order, with
    conditional edges for routing and reflection.

    Returned as Any: LangGraph's StateGraph is generic over a TypedDict
    state type, while this pipeline carries a plain dict[str, Any]
    (QueryState). Pinning a concrete StateT here would force the whole
    pipeline onto a TypedDict and change its public shape; Any keeps the
    documented dict contract instead.
    """

    graph: Any = StateGraph(dict)

    # Add the 5 pipeline nodes as pure functions
    graph.add_node("query_intent", query_intent)
    graph.add_node("retrieve", retrieve)
    graph.add_node("specialist_dispatch", specialist_dispatch)
    graph.add_node("synthesize", synthesize)
    graph.add_node("reflection", reflection)

    # Set the entry point
    graph.set_entry_point("query_intent")

    # Linear progression: query_intent -> retrieve -> specialist_dispatch
    graph.add_edge("query_intent", "retrieve")
    graph.add_edge("retrieve", "specialist_dispatch")

    # After specialist dispatch, route to synthesize
    graph.add_edge("specialist_dispatch", "synthesize")

    # Reflection edge to synthesize (gaps handled within reflection node)
    graph.add_edge("synthesize", "reflection")

    # Exit point after reflection
    graph.add_edge("reflection", END)

    return graph.compile()


# ---------------------------------------------------------------------------
# Pipeline entry point: run a query through the LangGraph agent pipeline
# ---------------------------------------------------------------------------


def _fallback_after_loops(state: dict[str, Any]) -> dict[str, Any]:
    """Deterministic extractive answer when reflection is exhausted."""

    state = increment_reflection_loops(state)
    state = set_self_reflection_triggered(state, True)
    ctx = state.get("retrieved_context", [])
    parts = [node.get("text", "") for node in ctx if node.get("text", "")]
    citations = [node.get("id", "") for node in ctx if node.get("text", "")]
    answer = " ".join(parts) if parts else "No answer found."
    state = with_answer(state, answer, citations)
    return with_confidence(state, 0.3)


async def run_agent_pipeline(
    query: str,
    query_type: str | None = None,
    max_reflection_loops: int = MAX_REFLECTION_LOOPS,
    retrieved_context: list[dict[str, Any]] | None = None,
    driver: Any | None = None,
    repository: Any | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Run one query through the compiled LangGraph pipeline."""

    state = initial_state(
        query=query,
        query_type=query_type or "FACTUAL",
        retrieved_context=retrieved_context,
        driver=driver,
        repository=repository,
    )
    state = await build_agent_graph().ainvoke(state)
    if state.get("reflection_loops", 0) > max_reflection_loops:
        state = _fallback_after_loops(state)
    return state


# The agent_status event is published by the query service
# (app/query/service.py::_publish_agent_status) after this pipeline
# returns, so this module stays a pure state transformer.
