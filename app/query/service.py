"""Query service layer: one answer payload for both query endpoints.

`/query` and `/query/stream` both call `process_query`, so the same retrieval
cannot yield two different answers (it used to: the stream had its own answer
text and a hardcoded confidence breakdown).

Two retrieval paths, one payload:
- FACTUAL/simple queries -> hybrid retrieval (BM25 + vector -> RRF).
- CAUSAL/TEMPORAL/EXPERTISE/COMPLEX queries -> the agent pipeline, which runs
  the same retrieval before its specialists.

Rule R-101: named constants come from app.shared.constants.
Rule R-54: parameterised queries only.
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
from app.query.answer import build_answer
from app.retrieval import query_type_name, retrieve_and_fuse
from app.retrieval.hallucination_guard import guard_answer
from app.retrieval.results import item_id, item_text

# ---------------------------------------------------------------------------
# Redis query cache (Blueprint 2.7)
# key = sha256(normalized_question + filters_json + cache_version)
# TTL in constants: QUERY_CACHE_TTL_SECONDS
# ---------------------------------------------------------------------------
from app.shared.constants import (
    AGENT_STATUS_CHANNEL,
    CACHE_VERSION,
    QUERY_CACHE_TTL_SECONDS,
)
from app.shared.llm_client import LLMUnavailableError
from app.shared.logger import get_logger

logger = get_logger(__name__)

_agent_graph: Any = None
_COORDINATOR_AGENT = "coordinator"
_HYBRID_AGENT = "retrieval-hybrid"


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
    """Lowercase, strip and collapse whitespace, for the cache key."""

    return " ".join(question.strip().lower().split())


def _cache_key(question: str, filters: Any | None, version: int = 1) -> str:
    """The Redis cache key for one question and filter set."""

    normalized = _normalize_question(question)
    filters_json = json.dumps(filters, sort_keys=True) if filters else ""
    composite = f"{normalized}{filters_json}{CACHE_VERSION}"
    return f"query:{hashlib.sha256(composite.encode()).hexdigest()}"


async def get_cached_query(
    redis_client: Any, question: str, filters: Any | None, version: int = 1
) -> dict[str, Any] | None:
    """Return a cached result dict, or None on a miss."""

    raw = await redis_client.get(_cache_key(question, filters, version))
    if raw is None:
        return None
    try:
        parsed: Any = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def set_cached_query(
    redis_client: Any,
    question: str,
    filters: Any | None,
    version: int,
    result: dict[str, Any],
) -> None:
    """Store a query result with the configured TTL."""

    await redis_client.set(
        _cache_key(question, filters, version),
        json.dumps(result),
        ex=QUERY_CACHE_TTL_SECONDS,
    )


async def invalidate_query_cache(redis_client: Any) -> None:
    """Invalidate all cached query results (Phase 10).

    Called when new data is ingested to ensure stale answers are not served.
    """

    try:
        keys = await redis_client.keys("query:*")
        if keys:
            await redis_client.delete(*keys)
    except Exception:
        logger.warning("query.cache_invalidation_failed", exc_info=True)


# ---------------------------------------------------------------------------
# Agent pipeline path (Phase 8)
# ---------------------------------------------------------------------------


def _node_properties(node: dict[str, Any]) -> dict[str, Any]:
    """A retrieved node's property bag (nested or flat)."""

    props = node.get("properties")
    return props if isinstance(props, dict) else node


def _node_text(node: dict[str, Any]) -> str:
    """Human-readable text of a retrieved node, or ""."""

    return item_text(node)


def _node_id(node: dict[str, Any]) -> str:
    """Id of a retrieved node, or "" when it has none."""

    try:
        return item_id(node)
    except ValueError:
        return ""


def _agents_used(state: dict[str, Any]) -> list[str]:
    """The coordinator and every specialist that actually ran."""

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


async def _llm_answer(question: str, fused: list[dict[str, Any]]) -> str | None:
    """Ask the configured LLM for an answer, or None when none is available."""

    from app.config import get_settings

    if not get_settings().nvidia_api_key:
        return None

    from app.shared.llm_client import chat_completion

    context = "\n".join(text for node in fused if (text := _node_text(node)))
    prompt = (
        "Context:\n" + context + "\n\nQuestion: " + question + "\n"
        "Answer only from the context above."
    )
    try:
        result = await chat_completion(
            model="nvidia-fast",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=512,
        )
    except LLMUnavailableError:
        return None
    content = result.text
    return content.strip() if isinstance(content, str) and content.strip() else None


def _guarded_answer(answer: str, fused: list[dict[str, Any]]) -> str:
    """Kept text after the Phase 7b guard."""

    if not answer:
        return ""
    return str(guard_answer(answer, fused).get("filtered_answer") or "").strip()


async def process_query_agent_pipeline(
    question: str,
    *,
    query_type: str | None = None,
    max_reflection_loops: int = MAX_REFLECTION_LOOPS,
    filters: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Run the agent pipeline over real retrieval and return the payload."""

    retrieval = await retrieve_and_fuse(question, filters=filters)
    fused = list(retrieval.get("fused_results") or [])
    qtype = query_type or str(retrieval.get("query_type") or "FACTUAL")

    # Publish initial agent status (coordinator only) before the pipeline runs
    await _publish_agent_status(
        {"query_type": qtype, "agents_used": [_COORDINATOR_AGENT], "confidence": 0.0},
        question,
    )

    state = await run_agent_pipeline(
        query=question,
        query_type=qtype,
        max_reflection_loops=max_reflection_loops,
        retrieved_context=fused,
    )

    payload = build_answer(
        fused=fused,
        query_type=qtype,
        agents_used=_agents_used(state),
        llm_answer=await _llm_answer(question, fused),
    )
    result = {
        **payload,
        **retrieval,
        "query_type": qtype,
        "fused_results": fused,
        "retrieved_context": fused,
        "formatted_output": payload,
        "state": state,
    }
    # Publish final agent status with all agents that ran
    await _publish_agent_status(result, question)
    return result


async def _publish_agent_status(result: dict[str, Any], question: str) -> None:
    """Publish an agent_status event to AGENT_STATUS_CHANNEL.

    Skipped with a warning when Redis is unreachable: the query still
    succeeds, and the stream simply sees no progress events.
    """

    event = {
        "event": "agent_status",
        "query": question,
        "query_type": result.get("query_type", "FACTUAL"),
        "agents_used": list(result.get("agents_used", [])),
        "confidence": result.get("confidence", 0.0),
        "answer": result.get("answer"),
        "timestamp": datetime.now(UTC).isoformat(),
    }
    try:
        from app.database.redis import get_client

        await get_client().publish(AGENT_STATUS_CHANNEL, json.dumps(event))
    except Exception:
        logger.warning("agent_status.publish_skipped", exc_info=True)


# ---------------------------------------------------------------------------
# Hybrid retrieval path (Phase 7)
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
    """Hybrid retrieval plus the shared answer payload."""

    retrieval = await retrieve_and_fuse(
        question,
        bm25_top_k=bm25_top_k,
        vector_top_k=vector_top_k,
        k_rrf=k_rrf,
        apply_temporal=apply_temporal,
        now=now,
        filters=filters,
    )
    fused = list(retrieval.get("fused_results") or [])
    qtype = str(retrieval.get("query_type") or "FACTUAL")
    payload = build_answer(
        fused=fused,
        query_type=qtype,
        agents_used=[_HYBRID_AGENT],
        llm_answer=await _llm_answer(question, fused),
    )
    return {
        **retrieval,
        **payload,
        "fused_results": fused,
        "retrieved_context": fused,
    }


# ---------------------------------------------------------------------------
# Main query entry point
# ---------------------------------------------------------------------------


async def process_query(
    question: str,
    *,
    use_agent_pipeline: bool | None = None,
    filters: dict[str, str | None] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Route one question and return a payload both endpoints can serve."""

    from app.retrieval.classifier import classify_query_type

    query_type = query_type_name(classify_query_type(question))

    if use_agent_pipeline is None:
        agent_path_query_types = {"CAUSAL", "TEMPORAL", "EXPERTISE", "COMPLEX"}
        use_agent_pipeline = query_type in agent_path_query_types

    # Check query cache first (Phase 10)
    try:
        from app.database.redis import get_client as _get_redis_client

        _redis_client = _get_redis_client()
        cached = await get_cached_query(_redis_client, question, filters)
        if cached is not None:
            logger.info("query.cache_hit", question=question[:50])
            return cached
    except Exception:
        logger.warning("query.cache_check_failed", exc_info=True)

    if use_agent_pipeline:
        result = await process_query_agent_pipeline(
            question, query_type=query_type, filters=filters
        )
    else:
        result = await process_query_hybrid(question, filters=filters)

    # Store in cache (Phase 10)
    try:
        from app.database.redis import get_client as _get_redis_client

        _redis_client = _get_redis_client()
        await set_cached_query(_redis_client, question, filters, CACHE_VERSION, result)
    except Exception:
        logger.warning("query.cache_store_failed", exc_info=True)

    return result
