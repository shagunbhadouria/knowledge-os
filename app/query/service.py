from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from app.agents.coordinator import (
    MAX_REFLECTION_LOOPS,
    build_agent_graph,
    run_agent_pipeline,
)
from app.config import get_settings
from app.query.answer import answer_evidence, build_answer
from app.query.cache import (
    check_query_cache,
    invalidate_query_cache,  # noqa: F401
    store_query_cache,
)
from app.retrieval import query_type_name, retrieve_and_fuse
from app.retrieval.classifier import is_system_meta_question
from app.retrieval.hallucination_guard import guard_answer
from app.shared.constants import CACHE_VERSION
from app.shared.llm_client import LLMUnavailableError
from app.shared.llm_privacy import filter_to_llm
from app.shared.logger import get_logger
from app.websearch.fallback import apply_web_fallback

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

    settings = get_settings()
    if not settings.nvidia_api_key:
        logger.info("query.llm_skipped", reason="no_api_key")
        return None

    from app.retrieval.results import item_text

    allowed = await filter_to_llm(fused)
    if not allowed:
        logger.info("query.llm_skipped", reason="only_unvetted_evidence")
        return None

    _parts = []
    for _i, _item in enumerate(allowed, start=1):
        _nt = _item.get("node_type", "Concept")
        _props = _item.get("properties")
        _sn = _props.get("source", "") if isinstance(_props, dict) else ""
        _parts.append(f"[E{_i}] type={_nt} source={_sn} text={item_text(_item)}")
    context = "\n".join(_parts)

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


# fmt: off
async def process_query_agent_pipeline(
    question: str,
    *,
    query_type: str | None = None,
    max_reflection_loops: int = MAX_REFLECTION_LOOPS,
    filters: dict[str, str | None] | None = None,
) -> dict[str, Any]:
    """Run the agent pipeline over real retrieval and return the payload."""
    _retrieval_start = time.perf_counter()
    retrieval = await retrieve_and_fuse(question, filters=filters)
    _retrieval_latency_ms = (time.perf_counter() - _retrieval_start) * 1000.0
    fused = list(retrieval.get("fused_results") or [])
    qtype = query_type or str(retrieval.get("query_type") or "FACTUAL")
    try:
        from app.database.neo4j import get_driver
        driver = get_driver()
    except Exception:  # noqa: BLE001
        driver = None
    from app.graph import repository as _repo

    state = await run_agent_pipeline(
        query=question,
        query_type=qtype,
        max_reflection_loops=max_reflection_loops,
        retrieved_context=fused,
        driver=driver,
        repository=_repo,
    )
    specialist_answer = state.get("answer") if isinstance(state, dict) else None
    if not isinstance(specialist_answer, str) or not specialist_answer:
        specialist_answer = await _llm_answer(question, fused)
    payload = build_answer(
        fused=answer_evidence(fused, state),
        query_type=qtype,
        agents_used=_agents_used(state),
        llm_answer=specialist_answer,
    )
    result = {
        **payload,
        **retrieval,
        "query_type": qtype,
        "fused_results": fused,
        "retrieved_context": fused,
        "formatted_output": payload,
        "state": state,
        "retrieval_latency_ms": round(_retrieval_latency_ms, 2),
    }
    return result

# fmt: on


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

    _retrieval_start = time.perf_counter()
    retrieval = await retrieve_and_fuse(
        question,
        bm25_top_k=bm25_top_k,
        vector_top_k=vector_top_k,
        k_rrf=k_rrf,
        apply_temporal=apply_temporal,
        now=now,
        filters=filters,
    )
    _retrieval_latency_ms = (time.perf_counter() - _retrieval_start) * 1000.0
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
        "retrieval_latency_ms": round(_retrieval_latency_ms, 2),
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
        "confidence": None,
        "confidence_breakdown": {
            "source_count": 0,
            "recency_score": 0.0,
            "contradiction_penalty": 0.0,
            "verification_bonus": 0.0,
        },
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

    web_enabled = get_settings().web_fallback_enabled
    cached = await check_query_cache(
        question, filters, web_fallback_enabled=web_enabled
    )
    if cached is not None:
        return cached

    if use_agent_pipeline:
        result = await process_query_agent_pipeline(
            question, query_type=query_type, filters=filters
        )
    else:
        result = await process_query_hybrid(question, filters=filters)
    result = await apply_web_fallback(question, result)
    await store_query_cache(
        question,
        filters,
        CACHE_VERSION,
        result,
        web_fallback_enabled=web_enabled,
    )
    return result
