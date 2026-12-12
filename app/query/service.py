"""Query service layer for the OmniRAG application.

Wires the LangGraph agent pipeline into the query handling path.
Provides both Phase 7 hybrid retrieval path and Phase 8 agent pipeline path.

Rule R-101: named constants come from app.shared.constants.
Rule R-33: shared schemas live in app/shared/schemas.py.
Rule R-36: fail fast on startup if config missing.
Rule R-54: parameterised queries only.
Rule R-48: this module issues Cypher and returns typed domain objects.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from app.agents.coordinator import (
    MAX_REFLECTION_LOOPS,
    build_agent_graph,
    run_agent_pipeline,
)
from app.retrieval import retrieve_and_fuse
from app.retrieval.confidence_scorer import score_from_retrieval
from app.retrieval.hallucination_guard import guard_answer

# ---------------------------------------------------------------------------
# Redis query cache (Phase 8 / Blueprint 2.7)
# key = sha256(normalized_question + filters_json + cache_version)
# TTL in constants: QUERY_CACHE_TTL_SECONDS = 300
# Invalidation via version counter incremented by ingestion consumer
# ---------------------------------------------------------------------------
from app.shared.constants import (
    AGENT_STATUS_CHANNEL,
    CACHE_VERSION,
    CITATION_EXCERPT_MAX_CHARS,
    QUERY_CACHE_TTL_SECONDS,
    ZERO_EVIDENCE_MESSAGE,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)

_agent_graph: Any = None

#: Agent recorded on every agent-path answer (Blueprint 8.1 coordinator).
_COORDINATOR_AGENT = "coordinator"


def get_agent_graph() -> Any:
    """Lazy-initialize and return the LangGraph agent graph instance."""
    global _agent_graph
    if _agent_graph is None:
        _agent_graph = build_agent_graph()
    return _agent_graph


# ---------------------------------------------------------------------------
# Query cache helpers
# ---------------------------------------------------------------------------


def _normalize_question(question: str) -> str:
    """Normalize a question for use in cache keys.

    - Lowercase and strip whitespace
    - Collapse internal runs of whitespace to single space
    - This ensures that semantically identical questions with
      different capitalisation/spacing map to the same cache key.
    """
    return " ".join(question.strip().lower().split())


def _cache_key(question: str, filters: Any | None, version: int = 1) -> str:
    """Compute the Redis cache key for a query.

    Format: "query:{sha256(normalized_question + filters_json + version)}"

    Args:
        question: The user's question.
        filters: Optional query filters dict (serialised to JSON).
        version: Cache version counter. Incremented when the schema
            or caching strategy changes, forcing a cache miss for old
            queries.

    Returns:
        The full Redis cache key string.
    """
    normalized = _normalize_question(question)
    filters_json = json.dumps(filters, sort_keys=True) if filters else ""
    composite = f"{normalized}{filters_json}{CACHE_VERSION}"
    return f"query:{hashlib.sha256(composite.encode()).hexdigest()}"


async def get_cached_query(
    redis_client: Any, question: str, filters: Any | None, version: int = 1
) -> dict[str, Any] | None:
    """Look up a previously cached query result from Redis.

    If a cached result exists and has not expired (TTL), return it.
    Otherwise return None to indicate a cache miss.

    Args:
        redis_client: Async Redis client instance.
        question: The user's question.
        filters: Optional query filters dict.
        version: Cache version counter (default 1).

    Returns:
        The cached dict result, or None if not found / expired.
    """
    key = _cache_key(question, filters, version)
    raw = await redis_client.get(key)
    if raw is None:
        return None
    try:
        parsed: Any = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    # A cache entry written by another shape (or by hand) is a miss, not a
    # dict: json.loads returns Any, so narrow before returning it.
    return parsed if isinstance(parsed, dict) else None


async def set_cached_query(
    redis_client: Any,
    question: str,
    filters: Any | None,
    version: int,
    result: dict[str, Any],
) -> None:
    """Store a query result in the Redis cache with TTL.

    The cache entry expires after QUERY_CACHE_TTL_SECONDS (300s).

    Args:
        redis_client: Async Redis client instance.
        question: The user's question.
        filters: Optional query filters dict.
        version: Cache version counter.
        result: The query result dict to cache.
    """
    key = _cache_key(question, filters, version)
    await redis_client.set(key, json.dumps(result), ex=QUERY_CACHE_TTL_SECONDS)


# ---------------------------------------------------------------------------
# Query processing: agent pipeline path (Phase 8)
# ---------------------------------------------------------------------------


async def process_query_agent_pipeline(
    question: str,
    *,
    query_type: str | None = None,
    max_reflection_loops: int = MAX_REFLECTION_LOOPS,
    filters: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Process a query through the LangGraph agent pipeline (Phase 8).

    Retrieval runs here, before the pipeline: the pipeline has no
    retrieval node of its own, so an empty retrieved_context left every
    specialist with no evidence and produced an empty answer. The fused
    nodes now seed the pipeline's initial state.

    Args:
        question: The user's question.
        query_type: Optional pre-classified query type.
        max_reflection_loops: Maximum reflection loop iterations (bounded
            by MAX_REFLECTION_LOOPS, default 3).
        filters: Optional {date_from?, date_to?, source_type?} from the
            POST /query body (Blueprint 2.4).

    Returns:
        Final state dict whose formatted_output always carries a non-empty
        answer, citations, confidence, query_type and agents_used.
    """

    retrieval = await retrieve_and_fuse(question, filters=filters)
    fused = list(retrieval.get("fused_results") or [])

    state = run_agent_pipeline(
        query=question,
        query_type=query_type or str(retrieval.get("query_type") or "FACTUAL"),
        max_reflection_loops=max_reflection_loops,
        retrieved_context=fused,
    )

    formatted = _build_formatted_output(state, fused)
    state["retrieved_context"] = fused
    state["formatted_output"] = formatted
    state["answer"] = formatted["answer"]
    state["citations"] = [c["source_id"] for c in formatted["citations"]]
    state["confidence"] = formatted["confidence"]
    state["agents_used"] = formatted["agents_used"]

    await _publish_agent_status(state, question)
    return state


def _node_properties(node: dict[str, Any]) -> dict[str, Any]:
    """Return a retrieved node's property bag (nested or flat)."""
    props = node.get("properties")
    return props if isinstance(props, dict) else node


def _node_text(node: dict[str, Any]) -> str:
    """Return the human-readable text of a retrieved node, or ""."""
    props = _node_properties(node)
    for key in ("text", "statement", "content_preview", "name", "canonical_name"):
        value = props.get(key) or node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    aliases = props.get("aliases") or node.get("aliases")
    if isinstance(aliases, list) and aliases:
        first = aliases[0]
        if isinstance(first, str) and first.strip():
            return first.strip()
    return ""


def _node_id(node: dict[str, Any]) -> str:
    """Return the id of a retrieved node, or ""."""
    props = _node_properties(node)
    for key in ("id", "uid", "name", "canonical_name", "statement", "text"):
        value = node.get(key) or props.get(key)
        if value:
            return str(value)
    return ""


def _agents_used(state: dict[str, Any]) -> list[str]:
    """List the coordinator and every specialist that actually ran."""
    agents = [_COORDINATOR_AGENT]
    outputs = state.get("specialist_outputs") or {}
    if isinstance(outputs, dict):
        for output in outputs.values():
            if not isinstance(output, dict):
                continue
            name = output.get("specialist")
            if isinstance(name, str) and name and name not in agents:
                agents.append(name)
    return agents


def _extractive_answer(fused: list[dict[str, Any]]) -> str:
    """Deterministic non-LLM answer built only from retrieved node text."""
    lines: list[str] = []
    for node in fused:
        text = _node_text(node)
        if text:
            lines.append("- " + text)
    if not lines:
        return ""
    return "Based on the knowledge graph:\n" + "\n".join(lines)


def _llm_answer(question: str, fused: list[dict[str, Any]]) -> str | None:
    """Ask the configured LLM for an answer, or None if none is available."""
    from app.config import get_settings

    if not get_settings().nvidia_api_key:
        return None

    from app.agents.llm_router import Provider, call_llm

    context = "\n".join(text for node in fused if (text := _node_text(node)))
    prompt = (
        "Context:\n" + context + "\n\nQuestion: " + question + "\n"
        "Answer only from the context above."
    )
    result, error = call_llm(prompt, provider=Provider.NVIDIA)
    if error is not None:
        logger.warning("agent_path.llm_error", error=error)
        return None
    content = result.get("content")
    return content.strip() if isinstance(content, str) and content.strip() else None


def _guarded_answer(answer: str, fused: list[dict[str, Any]]) -> str:
    """Run the Phase 7b hallucination guard; return the kept text only."""
    if not answer:
        return ""
    guarded = guard_answer(answer, fused)
    return str(guarded.get("filtered_answer") or "").strip()


def _build_formatted_output(
    state: dict[str, Any], fused: list[dict[str, Any]]
) -> dict[str, Any]:
    """Build the answer payload from real retrieved nodes (Blueprint 8.5).

    Zero evidence returns the Blueprint 8.5 message, never an empty
    answer: no retrieval, or every claim stripped by the guard.
    """
    answer = ""
    if fused:
        llm_text = _llm_answer(str(state.get("query") or ""), fused)
        answer = _guarded_answer(llm_text or "", fused)
        if not answer:
            answer = _guarded_answer(_extractive_answer(fused), fused)

    citations: list[dict[str, Any]] = []
    confidence = 0.0
    if answer:
        for node in fused:
            text = _node_text(node)
            if not text:
                continue
            url = _node_properties(node).get("url")
            citations.append(
                {
                    "source_id": _node_id(node),
                    "url": url if isinstance(url, str) else None,
                    "excerpt": text[:CITATION_EXCERPT_MAX_CHARS],
                }
            )
        confidence = score_from_retrieval(fused)

    return {
        "answer": answer or ZERO_EVIDENCE_MESSAGE,
        "citations": citations,
        "confidence": confidence,
        "query_type": str(state.get("query_type") or "FACTUAL"),
        "agents_used": _agents_used(state),
    }


async def _publish_agent_status(state: dict[str, Any], question: str) -> None:
    """Publish an agent_status event to AGENT_STATUS_CHANNEL.

    The event is bridged to the /query/stream SSE endpoint so clients see
    agent activity in real time. If Redis is unreachable the query still
    succeeds: the publish is skipped with a warning log.

    Args:
        state: The agent pipeline state dict.
        question: The original user question.
    """
    event = {
        "event": "agent_status",
        "query": question,
        "query_type": state.get("query_type", "FACTUAL"),
        "agents_used": list(state.get("agents_used", [])),
        "reflection_loops": state.get("reflection_loops", 0),
        "confidence": state.get("confidence", 0.0),
        "answer": state.get("answer"),
        "timestamp": datetime.now(UTC).isoformat(),
    }

    try:
        from app.database.redis import get_client

        await get_client().publish(AGENT_STATUS_CHANNEL, json.dumps(event))
    except Exception:
        logger.warning("agent_status.publish_skipped", exc_info=True)


# ---------------------------------------------------------------------------
# Query processing: hybrid retrieval path (Phase 7)
# ---------------------------------------------------------------------------


async def process_query_hybrid(
    question: str,
    *,
    bm25_top_k: int = 10,
    vector_top_k: int = 10,
    k_rrf: int = 60,
    apply_temporal: bool = True,
    now: datetime | None = None,
    filters: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Process a query through the Phase 7 hybrid retrieval path.

    Simple queries bypass the LangGraph agent pipeline and use hybrid
    retrieval (BM25 + vector → RRF) with temporal filtering.

    Args:
        question: The user's question.
        bm25_top_k: Number of BM25 results.
        vector_top_k: Number of vector search results.
        k_rrf: RRF constant.
        apply_temporal: Whether to apply temporal filtering.
        now: Current time for temporal filtering.
        filters: Optional {date_from?, date_to?, source_type?} from the
            POST /query body (Blueprint 2.4).

    Returns:
        Retrieval result dict with fused results, query_type, etc.
    """

    result = await retrieve_and_fuse(
        question,
        bm25_top_k=bm25_top_k,
        vector_top_k=vector_top_k,
        k_rrf=k_rrf,
        apply_temporal=apply_temporal,
        now=now or datetime.now(),
        filters=filters,
    )
    return result


# ---------------------------------------------------------------------------
# Main query entry point: choose the right path
# ---------------------------------------------------------------------------


# Async because both paths await I/O: the hybrid path awaits
# retrieve_and_fuse directly, the agent path awaits the retrieval step
# inside process_query_agent_pipeline.
async def process_query(
    question: str,
    *,
    use_agent_pipeline: bool | None = None,
    filters: dict[str, str | None] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:  # noqa: E501
    """Main query entry point: chooses between agent pipeline and hybrid retrieval.

    The decision logic (Phase 7 → Phase 8 transition) is:
    - FACTUAL/simple queries → hybrid retrieval (Phase 7)
    - CAUSAL/TEMPORAL/EXPERTISE/COMPLEX queries → agent pipeline (Phase 8)
    - The query_type classifier determines the path

    Args:
        question: The user's question.
        use_agent_pipeline: Explicit override. If None, auto-detect based on
            query type.
        filters: Optional {date_from?, date_to?, source_type?} from the
            POST /query body. Passed to both paths.

    Returns:
        Either a hybrid retrieval result or an agent pipeline result.
    """

    # Classify the query type
    from app.retrieval.classifier import classify_query_type

    query_type = classify_query_type(question)

    # Auto-detect path: use agent pipeline for non-FACTUAL queries
    # FACTUAL queries use hybrid retrieval (Phase 7)
    if use_agent_pipeline is None:
        agent_path_query_types = {"CAUSAL", "TEMPORAL", "EXPERTISE", "COMPLEX"}
        use_agent_pipeline = query_type in agent_path_query_types
    else:
        # Use the explicitly provided query_type
        pass

    if use_agent_pipeline:
        return await process_query_agent_pipeline(
            question, query_type=query_type, filters=filters
        )
    return await process_query_hybrid(question, filters=filters)
