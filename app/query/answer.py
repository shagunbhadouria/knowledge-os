"""One answer builder for /query, /query/stream and the agent pipeline.

Both query endpoints used to build an answer their own way: the JSON endpoint
picked three nodes and put `- name: excerpt` lines together, the stream built
a different text and hardcoded its confidence breakdown. They now call this
function, so the same retrieval cannot produce two different answers.

No answer is invented: with no retrieved node, or with every sentence
rejected by the guard, the Blueprint 8.5 zero-evidence message is returned.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.retrieval.confidence_scorer import build_breakdown, score_confidence
from app.retrieval.hallucination_guard import guard_answer
from app.retrieval.results import item_id, item_text
from app.shared.constants import CITATION_EXCERPT_MAX_CHARS, ZERO_EVIDENCE_MESSAGE


def _recency_days(fused: list[dict[str, Any]]) -> int | None:
    """Days since the newest `valid_from` in the results, or None."""

    newest: datetime | None = None
    for item in fused:
        props = item.get("properties")
        bag = props if isinstance(props, dict) else item
        value = bag.get("valid_from")
        if not isinstance(value, str) or not value:
            continue
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        if newest is None or parsed > newest:
            newest = parsed
    if newest is None:
        return None
    return max(0, (datetime.now(UTC) - newest).days)


def build_citations(fused: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One citation per retrieved node that carries text."""

    citations: list[dict[str, Any]] = []
    for item in fused:
        text = item_text(item)
        if not text:
            continue
        props = item.get("properties")
        bag = props if isinstance(props, dict) else item
        url = bag.get("url")
        citations.append(
            {
                "source_id": item_id(item),
                "url": url if isinstance(url, str) else None,
                "excerpt": text[:CITATION_EXCERPT_MAX_CHARS],
            }
        )
    return citations


def _extractive_answer(fused: list[dict[str, Any]]) -> str:
    """Deterministic answer: one bullet per retrieved node, in rank order."""

    lines = [f"- {text}" for item in fused if (text := item_text(item))]
    if not lines:
        return ""
    return "Based on the knowledge graph:\n" + "\n".join(lines)


def build_answer(
    *,
    fused: list[dict[str, Any]],
    query_type: str,
    agents_used: list[str],
    llm_answer: str | None = None,
) -> dict[str, Any]:
    """Build the answer payload both endpoints return.

    Args:
        fused: retrieval results, best first.
        query_type: the classifier's label.
        agents_used: which pipeline produced this answer.
        llm_answer: an LLM answer to guard, when one is configured. No LLM
            means the deterministic extractive answer from the same nodes.
    """

    answer = ""
    guard: dict[str, Any] = {
        "supported": [],
        "rejected": [],
        "support_ratio": 1.0,
        "filtered_answer": "",
    }
    if fused:
        candidate = (llm_answer or "").strip() or _extractive_answer(fused)
        guard = guard_answer(candidate, fused)
        answer = str(guard["filtered_answer"]).strip()

    citations = build_citations(fused) if answer else []
    source_count = len({citation["source_id"] for citation in citations})
    recency_days = _recency_days(fused)
    breakdown = build_breakdown(source_count=source_count, recency_days=recency_days)
    confidence = (
        score_confidence(source_count=source_count, recency_days=recency_days)
        if answer
        else 0.0
    )

    return {
        "answer": answer or ZERO_EVIDENCE_MESSAGE,
        "citations": citations,
        "confidence": confidence,
        "confidence_breakdown": breakdown,
        "query_type": query_type,
        "agents_used": agents_used,
        "guard": {
            "claims_checked": len(guard["supported"]) + len(guard["rejected"]),
            "claims_rejected": len(guard["rejected"]),
        },
    }


__all__ = ["build_answer", "build_citations"]
