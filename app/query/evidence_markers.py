"""Parse [E1], [E2] evidence markers from LLM answers."""

from __future__ import annotations

import re
from typing import Any

from app.retrieval.results import item_text

_CONNECTIVE = frozenset(
    "and but or so because then yet however therefore thus also additionally "
    "furthermore".split()
)


def _verify_sentence(
    sentence: str,
    markers: list[str],
    evidence_map: dict[str, str],
    token_boundary: re.Pattern[str],
    marker_re: re.Pattern[str],
) -> bool:
    """True when every word in the sentence is in the cited evidence."""

    clean = marker_re.sub("", sentence).strip()
    words = set(token_boundary.findall(clean.lower()))
    # Support is checked against the union of ONLY the cited items.
    cited_words: set[str] = set()
    for eid in markers:
        cited_words |= set(token_boundary.findall(evidence_map.get(eid, "")))
    if not words:
        return True
    return words.issubset(cited_words)


def parse_evidence_markers(answer: str, fused: list[dict[str, Any]]) -> tuple[str, int]:
    """Parse [E1], [E2] markers from the LLM answer and verify each sentence.

    Returns the validated answer and the number of sentences stripped.
    Uses token-boundary matching (regex \\b), not substring.
    """

    if not fused:
        return answer, 0

    sentence_split = re.compile(r"(?<=[.!?])\s+|\n+")
    token_boundary = re.compile(r"\b\w+\b")
    marker_re = re.compile(r"\[E(\d+)\]")

    sentences = [p.strip() for p in sentence_split.split(answer) if p.strip()]
    kept: list[str] = []
    stripped = 0

    evidence_map: dict[str, str] = {}
    for index, item in enumerate(fused, start=1):
        text = item_text(item)
        if text:
            evidence_map[str(index)] = text.lower()

    for sentence in sentences:
        markers = marker_re.findall(sentence)
        if not markers:
            words = sentence.split()
            if words and words[0].lower() in _CONNECTIVE:
                kept.append(sentence)
            else:
                stripped += 1
            continue

        if _verify_sentence(sentence, markers, evidence_map, token_boundary, marker_re):
            kept.append(sentence)
        else:
            stripped += 1

    return " ".join(kept), stripped


__all__ = ["parse_evidence_markers"]
