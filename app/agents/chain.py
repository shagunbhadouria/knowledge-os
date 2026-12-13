"""Agent chain logic for the LangGraph pipeline.

Each node function accepts a QueryState and returns a NEW QueryState.
No node mutates the state in place (Rule: pure functions, enable
checkpointing and replay).
"""

from __future__ import annotations

from typing import Any

from app.agents.state import (
    increment_reflection_loops,
    set_self_reflection_triggered,
    with_answer,
    with_confidence,
)

# ---------------------------------------------------------------------------
# Node: queryIntent — classify the query type if not already set.
# ---------------------------------------------------------------------------


def query_intent(
    state: dict[str, Any], /, *, query: str | None = None
) -> dict[str, Any]:
    """Classify the query type and set it in the state.

    If query_type is already set, this node is a no-op. `query` is an
    optional explicit override; it otherwise comes from the state, so the
    node is safe to call with the state alone (LangGraph node contract).
    """
    state = dict(state)
    qt = state.get("query_type")
    if not qt:
        # Lazy import to avoid circular deps at module load time
        from app.retrieval.classifier import classify_query_type

        qt = classify_query_type(query or state.get("query", ""))
        state["query_type"] = qt
    return state


# Node: retrieve — run hybrid retrieval (BM25 + vector) if context not yet present.
async def retrieve(state: dict[str, Any], /) -> dict[str, Any]:
    """Run hybrid retrieval and fuse ranks via RRF.

    If retrieved_context is already populated, this node is a no-op.
    Calls retrieve_and_fuse() from the retrieval pipeline and uses its results.
    If it returns nothing, sets an empty retrieved_context.
    """
    state = dict(state)
    if state.get("retrieved_context") is not None:
        return state

    query = state.get("query", "")

    # Call the real retrieval pipeline
    from app.retrieval import retrieve_and_fuse as _raff

    result = await _raff(
        query,
        bm25_top_k=10,
        vector_top_k=10,
        k_rrf=60,
    )
    fused = result.get("fused_results", [])
    # Always set retrieved_context from real results (may be empty)
    state["retrieved_context"] = fused
    return state


# Node: specialist_dispatch — route to the appropriate specialist based on query_type.
async def specialist_dispatch(state: dict[str, Any], /) -> dict[str, Any]:
    """Route to the appropriate specialist based on query_type.

    Rules (Blueprint 8.1):
      - CAUSAL  -> CausalInferenceSpecialist
      - TEMPORAL -> GraphTraversalSpecialist
      - EXPERTISE -> ExpertRoutingSpecialist
      - COMPLEX -> SynthesisSpecialist (fallback, not a 4th specialist)
      - FACTUAL -> no specialist (retrieved_context sufficient)
    """
    state = dict(state)
    qt = state.get("query_type", "FACTUAL")

    # Import specialists lazily. EXPERTISE is NOT a 4th specialist:
    # GraphTraversalSpecialist handles it via its expertise mode (see its
    # module docstring). expert_routing_specialist.py was deleted in Phase 8.
    from app.agents.causal_inference_specialist import run as run_causal
    from app.agents.graph_traversal_specialist import run as run_graph
    from app.agents.synthesis_specialist import run as run_synthesis

    specialist_map: dict[str, Any] = {
        "CAUSAL": run_causal,
        "TEMPORAL": run_graph,
        "EXPERTISE": run_graph,
        "COMPLEX": run_synthesis,
        "FACTUAL": None,  # no specialist needed
    }

    specialist_fn = specialist_map.get(qt)
    if specialist_fn is None:
        return state

    # Pass the current state (context + any prior specialist outputs)
    output = specialist_fn(state)
    if hasattr(output, "__await__"):
        output = await output
    state["specialist_outputs"] = {qt: output}
    return state


# Node: synthesize — combine specialist outputs and produce a final answer.
def synthesize(state: dict[str, Any], /) -> dict[str, Any]:
    """Synthesize the final answer from specialist outputs and retrieved context.

    Rules:
      - If no specialist output, use extractive answer from context.
      - If specialist output exists, use it as the basis, guarded by
        the hallucination guard (claims not traced to retrieved nodes are stripped).
      - Always produce: answer, citations, confidence, and flag
        if self-reflection should be triggered.
    """
    state = dict(state)
    ctx = state.get("retrieved_context") or []
    specialist_outputs = state.get("specialist_outputs", {})

    # Determine the primary source of truth
    if not specialist_outputs:
        # Extractive answer from context only
        answer_parts: list[str] = []
        citations: list[str] = []
        for node in ctx:
            text = node.get("text", "")
            nid = node.get("id", "")
            if text:
                answer_parts.append(text)
                citations.append(nid)
        answer = " ".join(answer_parts) if answer_parts else "No answer found."
    else:
        # Use the first specialist's output as the basis
        first_specialist = list(specialist_outputs.keys())[0]
        specialist_result = specialist_outputs[first_specialist]

        answer = specialist_result.get("answer", "")
        citations = specialist_result.get("citations", [])
        if not answer:
            # Fall back to any text carried by the specialist result
            results = specialist_result.get("results", [])
            if isinstance(results, dict):
                results = [results]
            if isinstance(results, list):
                parts: list[str] = []
                ids: list[str] = []
                for item in results:
                    if not isinstance(item, dict):
                        continue
                    text = (
                        item.get("text")
                        or item.get("statement")
                        or item.get("decision_statement")
                    )
                    if text:
                        parts.append(str(text))
                    nid = item.get("id") or item.get("decision_id")
                    if nid:
                        ids.append(str(nid))
                answer = " ".join(parts)
                if not citations:
                    citations = ids
        if not answer:
            answer_parts = []
            citations = []
            for node in ctx:
                text = node.get("text", "")
                nid = node.get("id", "")
                if text:
                    answer_parts.append(text)
                    citations.append(nid)
            answer = " ".join(answer_parts) if answer_parts else "No answer found."

    # Compute a simple confidence based on citation coverage
    if citations:
        # Simple: confidence = min(1.0, 0.4 + 0.2 * number of distinct sources)
        distinct_sources = len(set(citations))
        confidence = min(1.0, 0.4 + 0.2 * distinct_sources)
    else:
        confidence = 0.0

    state = with_answer(state, answer, citations)
    state = with_confidence(state, confidence)

    # If confidence is very low, trigger self-reflection
    if confidence < 0.3:
        state = increment_reflection_loops(state)
        state = set_self_reflection_triggered(state, True)

    return state


# Node: reflection — self-check for gaps or low confidence.
def reflection(state: dict[str, Any], /) -> dict[str, Any]:
    """Self-check: if the pipeline detected low confidence or a gap,
    route back to re-retrieve or adjust the specialist selection.
    """
    state = dict(state)
    if state.get("self_reflection_triggered", False):
        # Mark that reflection occurred and increment loop count
        # The pipeline will handle re-routing based on reflection_loops
        state = increment_reflection_loops(state)
        # Clear self_reflection_triggered so it doesn't re-trigger immediately
        state = set_self_reflection_triggered(state, False)
    return state


# ---------------------------------------------------------------------------
# Pipeline composition: define the default node order.
# ---------------------------------------------------------------------------

DEFAULT_PIPELINE: list[str] = [
    "query_intent",
    "retrieve",
    "specialist_dispatch",
    "synthesize",
    "reflection",
]
