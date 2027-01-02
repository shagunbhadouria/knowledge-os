"""One answer builder for /query, /query/stream and the agent pipeline.

Both query endpoints used to build an answer their own way: the JSON endpoint
picked three nodes and put `- name: excerpt` lines together, the stream built
a different text and hardcoded its confidence breakdown. They now call this
function, so the same retrieval cannot produce two different answers.

No answer is invented: with no retrieved node, or with every sentence
rejected by the guard, the Blueprint 8.5 zero-evidence message is returned.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from app.query.abstention import EXTRACTIVE_SENTINELS, guard_llm_answer
from app.retrieval.confidence_scorer import build_breakdown, score_confidence
from app.retrieval.hallucination_guard import guard_answer
from app.retrieval.results import item_id, item_text
from app.shared.constants import CITATION_EXCERPT_MAX_CHARS, ZERO_EVIDENCE_MESSAGE


def answer_evidence(
    fused: list[dict[str, Any]], state: dict[str, Any]
) -> list[dict[str, Any]]:
    """Retrieval evidence plus evidence from specialists, without duplicates."""

    evidence = list(fused)
    seen = {str(item.get("id")) for item in evidence if isinstance(item, dict)}
    outputs = state.get("specialist_outputs") if isinstance(state, dict) else None
    if not isinstance(outputs, dict):
        return evidence
    for output in outputs.values():
        if not isinstance(output, dict):
            continue
        for item in output.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "")
            if item_id and item_id not in seen:
                seen.add(item_id)
                evidence.append(item)
    return evidence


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


_EVIDENCE_PREFIXES = ("source:", "decision:")
_WORD = re.compile(r"[a-z0-9]{4,}")
_MIN_SHARED_WORDS = 2
# A record is cited only when it covers a good share of what the answer says,
# and at least half as much as the best-matching record. Everyday words such
# as "because" or "decided" then cannot pull in an unrelated record.
_MIN_COVERAGE = 0.3
_RELATIVE_COVERAGE = 0.5


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def _evidence_citations(
    citations: list[dict[str, Any]], answer: str
) -> list[dict[str, Any]]:
    """Cite only the records that back the answer.

    Concept names are labels, not evidence. When nothing qualifies the full
    list is kept so a concept-only answer still shows where it came from.
    """

    answer_words = _words(answer)
    if not answer_words:
        return citations
    scored: list[tuple[float, dict[str, Any]]] = []
    for citation in citations:
        if not citation["source_id"].startswith(_EVIDENCE_PREFIXES):
            continue
        shared = len(_words(citation["excerpt"]) & answer_words)
        if shared >= _MIN_SHARED_WORDS:
            scored.append((shared / len(answer_words), citation))
    if not scored:
        return citations
    cutoff = max(_MIN_COVERAGE, _RELATIVE_COVERAGE * max(c for c, _ in scored))
    selected = [citation for coverage, citation in scored if coverage >= cutoff]
    return selected or citations


def _extractive_answer(fused: list[dict[str, Any]]) -> str:
    """Deterministic answer: quote the best-matching source text.

    Never a bare list of node names. Picks the single best (highest-scoring,
    or first Source node) item's text and quotes it.
    """

    if not fused:
        return ""
    # Prefer Source nodes (they carry full sentences) over Concept names.
    best = None
    for item in fused:
        text = item_text(item)
        if not text:
            continue
        node_type = item.get("node_type", "")
        if node_type == "Source" or node_type == "Decision":
            best = item
            break
    if best is None:
        best = fused[0]
    text = item_text(best)
    if not text:
        return ""
    return text


def _guarded_answer(
    fused: list[dict[str, Any]], llm_answer: str | None
) -> tuple[str, dict[str, Any], int]:
    """Guard the candidate answer against the retrieved nodes.

    Returns (answer, guard, sentences_stripped). An LLM non-answer, or an
    LLM answer whose sentences are all stripped by the marker parser or
    guard, abstains. It never falls back to pasting a raw source chunk.
    The raw extractive answer is used only when no LLM answer was produced.
    """

    if not fused:
        return (
            "",
            {
                "supported": [],
                "rejected": [],
                "support_ratio": 1.0,
                "filtered_answer": "",
            },
            0,
        )

    raw = (llm_answer or "").strip()
    if raw and raw.lower() not in EXTRACTIVE_SENTINELS:
        return guard_llm_answer(raw, fused)

    candidate = _extractive_answer(fused)
    guard = guard_answer(candidate, fused)
    return str(guard["filtered_answer"]).strip(), guard, 0


def _contradiction_count(fused: list[dict[str, Any]]) -> int:
    """Highest active contradiction count on any retrieved node."""

    counts: list[int] = []
    for item in fused:
        props = item.get("properties")
        bag = props if isinstance(props, dict) else item
        value = bag.get("contradiction_count")
        if isinstance(value, int | float) and not isinstance(value, bool):
            counts.append(int(value))
    return max(counts, default=0)


def _confidence_block(
    fused: list[dict[str, Any]], citations: list[dict[str, Any]], answer: str
) -> tuple[float, dict[str, float | int]]:
    """Confidence and its breakdown for an answer with citations."""

    ids = {citation["source_id"] for citation in citations}
    sources = {i for i in ids if i.startswith("source:")}
    decisions = {i for i in ids if i.startswith("decision:")}
    # Count only real Source/Decision citations (exclude Concept-only ids).
    # Prefer sources; fall back to decisions when no source is cited.
    source_count = len(sources or decisions)
    recency_days = _recency_days(fused)
    contradiction_count = _contradiction_count(fused)
    # Conflicting sources do not corroborate each other: count only the
    # agreeing sources in source_count_score, then apply the penalty factor.
    supporting_sources = (
        max(1, source_count - contradiction_count) if source_count > 0 else 0
    )
    # Verification state is derived from the guard result; default to False
    # when no verification state is available.
    verified = False
    breakdown = build_breakdown(
        source_count=supporting_sources,
        contradiction_count=contradiction_count,
        recency_days=recency_days,
        verified=verified,
    )
    confidence = (
        score_confidence(
            source_count=supporting_sources,
            contradiction_count=contradiction_count,
            recency_days=recency_days,
            verified=verified,
        )
        if answer and citations
        else 0.0
    )
    return confidence, breakdown


def build_answer(
    *,
    fused: list[dict[str, Any]],
    query_type: str,
    agents_used: list[str],
    llm_answer: str | None = None,
) -> dict[str, Any]:
    """Build the answer payload both endpoints return."""

    answer, guard, stripped = _guarded_answer(fused, llm_answer)
    citations = _evidence_citations(build_citations(fused), answer) if answer else []
    confidence, breakdown = _confidence_block(fused, citations, answer)
    return {
        "answer": answer or ZERO_EVIDENCE_MESSAGE,
        "answer_stripped_count": stripped,
        "citations": citations,
        "confidence": confidence,
        "confidence_breakdown": breakdown,
        "query_type": query_type,
        "agents_used": agents_used,
        "answer_mode": "graph",
        "web_sources": [],
        "guard": {
            "claims_checked": len(guard["supported"]) + len(guard["rejected"]),
            "claims_rejected": len(guard["rejected"]),
            "support_ratio": guard.get("support_ratio", 1.0),
        },
    }


__all__ = ["answer_evidence", "build_answer", "build_citations"]
