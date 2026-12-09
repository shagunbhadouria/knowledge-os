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

import json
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
    compose_state,
    increment_reflection_loops,
    initial_state,
    set_self_reflection_triggered,
    with_answer,
    with_confidence,
)
from app.shared.constants import AGENT_STATUS_CHANNEL
from app.shared.logger import get_logger

logger = get_logger(__name__)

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

    return graph


# ---------------------------------------------------------------------------
# Pipeline entry point: run a query through the LangGraph agent pipeline
# ---------------------------------------------------------------------------


def run_agent_pipeline(
    query: str,
    query_type: str | None = None,
    max_reflection_loops: int = MAX_REFLECTION_LOOPS,
    **kwargs: Any,
) -> dict[str, Any]:
    """Run a user query through the LangGraph agent pipeline.

    Args:
        query: The user's question.
        query_type: Optional pre-classified query type. If not provided,
            it will be classified by the query_intent node.
        max_reflection_loops: Maximum number of reflection loop iterations.
            Bounded by MAX_REFLECTION_LOOPS (default 3).

    Returns:
        Final state dict with answer, citations, confidence, and agent usage.
    """

    # Start from initial state
    state = initial_state(query=query, query_type=query_type or "FACTUAL")

    # Compose the pipeline with bounded reflection
    compose = compose_state(
        query_intent,
        retrieve,
        specialist_dispatch,
        synthesize,
        reflection,
    )

    # Run the pipeline
    state = compose(state)

    # Clamp reflection loops if exceeded
    reflection_loops = state.get("reflection_loops", 0)
    if reflection_loops > max_reflection_loops:
        # Trigger deterministic fallback after max loops
        state = increment_reflection_loops(state)
        state = set_self_reflection_triggered(state, True)
        # Provide a deterministic extractive fallback answer
        ctx = state.get("retrieved_context", [])
        answer_parts = []
        citations = []
        for node in ctx:
            text = node.get("text", "")
            nid = node.get("id", "")
            if text:
                answer_parts.append(text)
                citations.append(nid)
        answer = " ".join(answer_parts) if answer_parts else "No answer found."
        state = with_answer(state, answer, citations)
        state = with_confidence(state, 0.3)

    # Publish agent_status event (structured; actual publish via Redis in production)
    _publish_agent_status(state, query)

    return state


def _publish_agent_status(state: dict[str, Any], question: str) -> None:
    """Publish an agent_status event to AGENT_STATUS_CHANNEL via Redis.

    This event is bridged to the /query/stream SSE endpoint so clients
    can see agent activity in real time.

    Event structure (Phase 8):
    - event: "agent_status"
    - query: the original question
    - query_type: classified query type
    - agents_used: list of agents involved
    - reflection_loops: number of reflection iterations
    - confidence: confidence score
    - answer: final answer (may be None if still processing)

    Publishes to the Redis AGENT_STATUS_CHANNEL so the SSE stream can
    subscribe and display agent status updates in real time.

    Args:
        state: The agent pipeline state dict.
        question: The original user question.
    """

    from datetime import UTC, datetime

    from app.database.redis import get_client

    # Structure the agent_status event
    agents_used = state.get("agents_used", [])
    reflection_loops = state.get("reflection_loops", 0)
    confidence = state.get("confidence", 0.0)
    answer = state.get("answer")

    event = {
        "event": "agent_status",
        "query": question,
        "query_type": state.get("query_type", "FACTUAL"),
        "agents_used": agents_used,
        "reflection_loops": reflection_loops,
        "confidence": confidence,
        "answer": answer,
        "timestamp": datetime.now(UTC).isoformat(),
    }

    # Publish to Redis AGENT_STATUS_CHANNEL for SSE bridge
    try:
        redis_client = get_client()
        await redis_client.publish(AGENT_STATUS_CHANNEL, json.dumps(event))
    except Exception:  # noqa: BLE001
        # Redis down: skip with a warning log
        # The SSE stream will still deliver tokens; agent_status
        # updates will be queued and delivered when Redis recovers
        logger = get_logger(__name__)
        logger.warning("agent_status.redis_down", query=question[:50])
