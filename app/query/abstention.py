"""Non-answer detection and LLM-answer validation for build_answer.

A model answer that says it found nothing is an abstention, not an answer.
An LLM answer whose sentences are all stripped must also abstain: it must
not fall back to pasting a raw source chunk with a confidence value.
"""

from __future__ import annotations

import re
from typing import Any

from app.query.evidence_markers import parse_evidence_markers
from app.retrieval.hallucination_guard import guard_answer

EXTRACTIVE_SENTINELS = frozenset(
    {"no answer found.", "no comparative analysis available."}
)

_ABSTENTION = re.compile(
    r"\b(?:does not mention|doesn't mention|do not mention|not mentioned|"
    r"no mention|does not contain|doesn't contain|not found|no information|"
    r"not enough information|no evidence|cannot find|can't find|"
    r"no relevant information|not in the (?:provided )?evidence|"
    r"not specified|not stated|no data)\b",
    re.IGNORECASE,
)


def is_abstention(text: str) -> bool:
    """True when the text says the evidence does not answer the question."""

    return bool(_ABSTENTION.search(text))


def abstain_guard(answer: str) -> dict[str, Any]:
    """Guard result for an abstention: every claim is rejected."""

    claims = [
        part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", answer) if part.strip()
    ]
    return {
        "supported": [],
        "rejected": claims,
        "support_ratio": 0.0,
        "filtered_answer": "",
    }


def guard_llm_answer(
    raw: str, fused: list[dict[str, Any]]
) -> tuple[str, dict[str, Any], int]:
    """Validate one LLM answer; return (answer, guard, stripped count)."""

    if is_abstention(raw):
        guard = abstain_guard(raw)
        return "", guard, len(guard["rejected"])
    if re.search(r"\[E\d+\]", raw):
        validated, stripped = parse_evidence_markers(raw, fused)
        clean = re.sub(r"\[E\d+\]", "", validated).strip()
        if clean and not is_abstention(clean):
            guard = guard_answer(clean, fused)
            filtered = str(guard.get("filtered_answer") or "").strip()
            if filtered:
                return filtered, guard, stripped
        guard = abstain_guard(raw)
        return "", guard, len(guard["rejected"])
    guard = guard_answer(raw, fused)
    filtered = str(guard.get("filtered_answer") or "").strip()
    if filtered:
        return filtered, guard, 0
    return "", guard, 0


__all__ = [
    "EXTRACTIVE_SENTINELS",
    "abstain_guard",
    "guard_llm_answer",
    "is_abstention",
]
