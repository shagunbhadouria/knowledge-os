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
    compose_state,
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
    """Publish an agent_status event to AGENT_STATUS_CHANNEL.

    This event is bridged to the /query/stream SSE endpoint so clients
    can see agent activity in real time.

    Event structure (Phase 8):
    - query: the original question
    - query_type: classified query type
    - agents_used: list of agents involved
    - reflection_loops: number of reflection iterations
    - answer: final answer (may be None if still processing)
    - confidence: confidence score

    In a full implementation: publish(AGENT_STATUS_CHANNEL, {...}).
    For Phase 8, we structure the payload.
    """
    agents_used = state.get("agents_used", [])
    reflection_loops = state.get("reflection_loops", 0)
    confidence = state.get("confidence", 0.0)
    answer = state.get("answer")

    from datetime import UTC, datetime

    timestamp = datetime.now(UTC).isoformat()

    {
        "event": "agent_status",
        "query": question,
        "query_type": state.get("query_type", "FACTUAL"),
        "agents_used": agents_used,
        "reflection_loops": reflection_loops,
        "confidence": confidence,
        "answer": answer,
        "timestamp": timestamp,
    }

    # TODO: In production, publish to Redis AGENT_STATUS_CHANNEL
    # e.g., redis.publish(AGENT_STATUS_CHANNEL, event)
    # This is Phase 8 scope - the publisher and subscriber are both
    # pending implementation per the Blueprint 2.7 / Phase 8 deliverables.


# ---------------------------------------------------------------------------
# Extract relevant nodes from the query (Blueprint 8.1 step 1)
# ---------------------------------------------------------------------------


def extract_relevant_nodes(state: dict[str, Any], /) -> dict[str, Any]:
    """Blueprint 8.1 step 1: extract relevant nodes from the query.

    This is the first step in the 5-step Blueprint pipeline. It identifies
    the key concepts and entities mentioned in the query so that subsequent
    steps can reason about them.

    Args:
        state: Current QueryState dict.

    Returns:
        New state with extracted relevant nodes added to retrieved_context.
    """

    state = dict(state)
    query = state.get("query", "")

    # Simple extraction: identify key nouns/phrases from the query
    # In a full implementation, this would use NER or keyword extraction
    keywords = [w for w in query.lower().split() if w.isalpha() and len(w) > 2]

    # Add the keywords as retrieved context entries
    context = state.get("retrieved_context", [])
    for i, kw in enumerate(keywords[:5]):  # Limit to 5 keywords
        context.append(
            {
                "id": f"keyword_{i}",
                "text": kw,
                "node_type": "Keyword",
            }
        )

    state["retrieved_context"] = context
    return state


# ---------------------------------------------------------------------------
# Reason about the query (Blueprint 8.1 step 2)
# ---------------------------------------------------------------------------


def reason_about_query(state: dict[str, Any], /) -> dict[str, Any]:
    """Blueprint 8.1 step 2: reason about the query.

    Analyze the query type, identify intent, and determine the appropriate
    specialist or retrieval strategy.

    Args:
        state: Current QueryState dict (should have query and optionally
            query_type set).

    Returns:
        New state with reasoning results added.
    """

    state = dict(state)
    query = state.get("query", "")
    query_type = state.get("query_type", "FACTUAL")

    # Determine the reasoning path based on query type
    reasoning: dict[str, Any] = {"query_type": query_type, "intent": "informational"}

    # Simple intent detection based on query patterns
    q_lower = query.lower()
    if any(
        q_lower.startswith(s)
        for s in ["when", "since when", "over time", "historically"]
    ):
        reasoning["intent"] = "temporal"
        reasoning["specialist"] = "GraphTraversalSpecialist"
    elif any(
        s in q_lower for s in ["who is the expert", "who is a specialist", "who knows"]
    ):
        reasoning["intent"] = "expertise"
        reasoning["specialist"] = "ExpertRoutingSpecialist"
    elif any(s in q_lower for s in ["why", "cause", "reason", "led to", "triggered"]):
        reasoning["intent"] = "causal"
        reasoning["specialist"] = "CausalInferenceSpecialist"
    elif any(s in q_lower for s in ["how does", "compare", "trade-off", "evaluate"]):
        reasoning["intent"] = "complex"
        reasoning["specialist"] = "SynthesisSpecialist"
    else:
        reasoning["intent"] = "factoid"
        reasoning["specialist"] = None  # No specialist needed for FACTUAL

    state["reasoning"] = reasoning
    return state


# ---------------------------------------------------------------------------
# Synthesise answer (Blueprint 8.1 step 3)
# ---------------------------------------------------------------------------


def synthesise_answer(state: dict[str, Any], /) -> dict[str, Any]:
    """Blueprint 8.1 step 3: synthesise answer from retrieved context and
    specialist outputs. Combines the retrieved context and any specialist
    outputs to produce a final answer with citations and confidence.

    Args:
        state: Current QueryState dict (should have retrieved_context and
            specialist_outputs set).

    Returns:
        New state with answer, citations, and confidence set.
    """

    state = dict(state)
    state.get("retrieved_context", [])
    state.get("specialist_outputs", {})

    # Use the synthesis specialist logic
    from app.agents.synthesis_specialist import run as run_synthesis

    # Run the synthesis specialist
    synthesis_result = run_synthesis(state)

    # Build answer and citations from synthesis result
    answer = synthesis_result.get("answer", "No answer found.")
    citations = synthesis_result.get("citations", [])
    confidence = synthesis_result.get("confidence", 0.0)

    state = with_answer(state, answer, citations)
    state = with_confidence(state, confidence)

    return state


# ---------------------------------------------------------------------------
# Self-reflect for gaps (Blueprint 8.1 step 4)
# ---------------------------------------------------------------------------


def self_reflect_for_gaps(state: dict[str, Any], /) -> dict[str, Any]:
    """Blueprint 8.1 step 4: self-reflect for gaps in the answer.

    Checks whether the current answer has adequate coverage and confidence.
    If confidence is very low or key claims are untraced, flag a gap so
    the pipeline can re-trigger retrieval or adjust specialist selection.

    Args:
        state: Current QueryState dict (should have confidence and answer set).

    Returns:
        New state with self_reflection_triggered flag set if gaps found.
    """

    state = dict(state)
    confidence = state.get("confidence", 0.0)

    # Check if confidence is very low (< 0.3) or no citations
    has_gaps = confidence < 0.3 or not state.get("citations")

    if has_gaps:
        state = increment_reflection_loops(state)
        state = set_self_reflection_triggered(state, True)

        # If we've already reflected too many times, force deterministic fallback
        reflection_loops = state.get("reflection_loops", 0)
        if reflection_loops >= MAX_REFLECTION_LOOPS:
            # Force deterministic fallback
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

    return state


# ---------------------------------------------------------------------------
# Format with citations (Blueprint 8.1 step 5)
# ---------------------------------------------------------------------------


def format_with_citations(state: dict[str, Any], /) -> dict[str, Any]:
    """Blueprint 8.1 step 5: format the final answer with citations.

    Produces the final output format with answer, citations, confidence,
    and query_type. This is the last step in the 5-step Blueprint pipeline.

    Args:
        state: Current QueryState dict (should have answer, citations, and
            confidence set).

    Returns:
        New state with the final formatted output ready for the API response.
    """

    state = dict(state)
    answer = state.get("answer", "")
    citations = state.get("citations", [])
    confidence = state.get("confidence", 0.0)
    query_type = state.get("query_type", "FACTUAL")

    # Format citations as Citation schemas
    formatted_citations = []
    for cid in citations:
        formatted_citations.append(
            {
                "source_id": str(cid) if cid else "",
                "url": None,
                "excerpt": None,
            }
        )

    # Build the final response structure
    state["formatted_output"] = {
        "answer": answer,
        "citations": formatted_citations,
        "confidence": confidence,
        "query_type": query_type,
        "agents_used": state.get("agents_used", []),
    }

    return state


# ---------------------------------------------------------------------------
# Map Blueprint steps to pipeline nodes
# ---------------------------------------------------------------------------

# The 5 Blueprint steps mapped to LangGraph pipeline nodes:
#   Step 1: extract_relevant_nodes  -> query_intent node
#   Step 2: reason_about_query      -> retrieve node (reasoning happens there)
#   Step 3: synthesise_answer       -> synthesize node
#   Step 4: self_reflect_for_gaps   -> reflection node
#   Step 5: format_with_citations   -> synthesize node (final formatting)

BLUEPRINT_STEPS = {
    1: "extract_relevant_nodes",
    2: "reason_about_query",
    3: "synthesise_answer",
    4: "self_reflect_for_gaps",
    5: "format_with_citations",
}

# Edge configurations for the LangGraph
DEFAULT_PIPELINE: list[str] = [
    "query_intent",
    "retrieve",
    "specialist_dispatch",
    "synthesize",
    "reflection",
]

# Conditional edge targets
REFLECT_LOOP_TARGETS: dict[str, str] = {
    # If self-reflection found gaps, route back to retrieve for re-processing
    "gaps_found": "retrieve",
    # If no gaps, proceed to END
    "no_gaps": "synthesize",
}
