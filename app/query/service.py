from __future__ import annotations

from datetime import datetime
from typing import Any

from app.agents.coordinator import (
    MAX_REFLECTION_LOOPS,
    build_agent_graph,
    run_agent_pipeline,
)
from app.query.answer import build_answer
from app.query.cache import (
    get_cached_query,
    invalidate_query_cache,  # noqa: F401
    set_cached_query,
)
from app.query.pubsub import _publish_agent_status
from app.retrieval import query_type_name, retrieve_and_fuse
from app.retrieval.classifier import is_system_meta_question
from app.retrieval.hallucination_guard import guard_answer
from app.shared.constants import CACHE_VERSION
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
    """Ask the LLM for an answer with numbered evidence markers."""

    from app.config import get_settings

    settings = get_settings()
    if not settings.nvidia_api_key:
        logger.info("query.llm_skipped", reason="no_api_key")
        return None

    # Label each evidence item with id, node type and source name.
    labeled_parts: list[str] = []
    for index, item in enumerate(fused, start=1):
        node_type = item.get("node_type", "Concept")
        source_name = ""
        props = item.get("properties")
        if isinstance(props, dict):
            source_name = props.get("source", "") or ""
        labeled_parts.append(f"[{index}] type={node_type} source={source_name}")
    context = "\n".join(labeled_parts)

    new_prompt = (
        "You answer using ONLY the numbered evidence items below. Write a complete "
        "answer (2-4 short paragraphs or a short list when evidence supports it). "
        "After every factual sentence add its evidence ids like [E2]. "
        "If evidence only partly answers, say what is covered and what is missing. "
        "Never add facts outside the evidence.\n\n"
        + context
        + "\n\nQuestion: "
        + question
        + "\n"
    )

    from app.shared.llm_client import chat_completion

    try:
        result = await chat_completion(
            model=settings.nvidia_model_smart,
            messages=[{"role": "user", "content": new_prompt}],
            max_tokens=512,
        )
    except LLMUnavailableError as exc:
        logger.warning("query.llm_fallback", reason=str(exc))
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


async def _meta_answer(question: str) -> dict[str, Any]:
    """Answer a system-meta question from stat queries, not retrieval."""

    from app.graph import repository

    counts = await repository.get_node_counts_by_label()
    entity_count = counts.get("Entity", 0)
    decision_count = counts.get("Decision", 0)
    source_count = counts.get("Source", 0)
    concept_count = counts.get("Concept", 0)
    gap_count = await repository.get_unanswered_question_count()

    q = question.strip().lower()
    if "verified documents" in q:
        answer = (
            f"The knowledge graph contains {source_count} sources, "
            f"{decision_count} decisions, {concept_count} concepts, "
            f"and {entity_count} entities. {gap_count} questions remain unanswered."
        )
    elif "how many sources" in q or "how many documents" in q:
        answer = f"There are {source_count} sources in the knowledge graph."
    else:
        answer = (
            f"Knowledge graph stats: {entity_count} entities, "
            f"{decision_count} decisions, {source_count} sources, "
            f"{concept_count} concepts, {gap_count} unanswered questions."
        )

    return {
        "answer": answer,
        "citations": [],
        "confidence": 1.0,
        "confidence_breakdown": {},
        "query_type": "META",
        "agents_used": ["meta-stats"],
        "fused_results": [],
        "retrieved_context": [],
        "guard": {
            "claims_checked": 0,
            "claims_rejected": 0,
            "support_ratio": 1.0,
        },
    }


async def process_query(
    question: str,
    *,
    use_agent_pipeline: bool | None = None,
    filters: dict[str, str | None] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Route one question and return a payload both endpoints can serve."""

    if is_system_meta_question(question):
        return await _meta_answer(question)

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
