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

# ---------------------------------------------------------------------------
# Redis query cache (Phase 8 / Blueprint 2.7)
# key = sha256(normalized_question + filters_json + cache_version)
# TTL in constants: QUERY_CACHE_TTL_SECONDS = 300
# Invalidation via version counter incremented by ingestion consumer
# ---------------------------------------------------------------------------
from app.shared.constants import CACHE_VERSION, QUERY_CACHE_TTL_SECONDS

_agent_graph: Any = None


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


def process_query_agent_pipeline(
    question: str,
    *,
    query_type: str | None = None,
    max_reflection_loops: int = MAX_REFLECTION_LOOPS,
) -> dict[str, Any]:
    """Process a query through the LangGraph agent pipeline (Phase 8).

    This routes the query through the full agent pipeline with specialist
    dispatch, synthesis, and reflection.

    Args:
        question: The user's question.
        query_type: Optional pre-classified query type.
        max_reflection_loops: Maximum reflection loop iterations (bounded
            by MAX_REFLECTION_LOOPS, default 3).

    Returns:
        Final state dict with answer, citations, confidence, and agent usage.
    """

    # Run the agent pipeline
    state = run_agent_pipeline(
        query=question,
        query_type=query_type,
        max_reflection_loops=max_reflection_loops,
    )

    # Publish agent_status event to Redis channel
    # In production: publish to AGENT_STATUS_CHANNEL via Redis pub/sub
    # For Phase 8, we structure the event for later bridging to /query/stream
    _publish_agent_status(state, question)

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

    In a full implementation, this would use the Redis client to publish
    to AGENT_STATUS_CHANNEL. For Phase 8, we structure the payload.

    Args:
        state: The agent pipeline state dict.
        question: The original user question.
    """

    # Structure the agent_status event
    agents_used = state.get("agents_used", [])
    reflection_loops = state.get("reflection_loops", 0)
    confidence = state.get("confidence", 0.0)
    answer = state.get("answer")

    _event = {
        "event": "agent_status",
        "query": question,
        "query_type": state.get("query_type", "FACTUAL"),
        "agents_used": agents_used,
        "reflection_loops": reflection_loops,
        "confidence": confidence,
        "answer": answer,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    del _event  # placeholder for future Redis publish

    # TODO: In production, publish to Redis AGENT_STATUS_CHANNEL
    # e.g., redis.publish(AGENT_STATUS_CHANNEL, event)
    # This is Phase 8 scope - the publisher and subscriber are both
    # pending implementation per the Blueprint 2.7 / Phase 8 deliverables.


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
    )
    return result


# ---------------------------------------------------------------------------
# Main query entry point: choose the right path
# ---------------------------------------------------------------------------


# Async because the hybrid path awaits retrieve_and_fuse; the agent path is
# synchronous but is returned from this coroutine unchanged.
async def process_query(
    question: str,
    *,
    use_agent_pipeline: bool | None = None,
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
        return process_query_agent_pipeline(question, query_type=query_type)
    return await process_query_hybrid(question)
