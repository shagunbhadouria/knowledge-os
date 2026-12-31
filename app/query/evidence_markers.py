"""Parse [E1], [E2] evidence markers from LLM answers."""

from __future__ import annotations

import re
from typing import Any

from app.retrieval.results import item_text

_CONNECTIVE = frozenset(
    "and but or so because then yet however therefore thus also additionally "
    "furthermore".split()
)

_STOPWORDS = frozenset(
    "the and for with that this from will was were are has have had not but "
    "into about when what why how they their there then than also been being "
    "used our you its can could would should may might must does did do is of "
    "to in on at by as an a it be or if so we i based".split()
)


def _verify_sentence(
    sentence: str,
    markers: list[str],
    evidence_map: dict[str, str],
    token_boundary: re.Pattern[str],
    marker_re: re.Pattern[str],
) -> bool:
    """When key entities/substantive words in the sentence are in the cited evidence."""

    clean = marker_re.sub("", sentence).strip()
    words = set(token_boundary.findall(clean.lower()))

    # Extract key entities from the original (non-lowercased) sentence: proper nouns
    # (cap initial, not all-caps), ALL-CAPS tokens, and tokens with digits. Skip the
    # first token unless it's all-caps or has a digit (English capitalises it anyway).
    entities: list[str] = []
    original_tokens = token_boundary.findall(clean)
    for idx, token in enumerate(original_tokens):
        proper = token[0].isupper() and not token.isupper() and len(token) >= 2
        shouted = token.isupper() and len(token) >= 2
        numeric = any(char.isdigit() for char in token)
        if not (proper or shouted or numeric):
            continue
        if idx == 0 and proper and not numeric:
            continue
        entities.append(token.lower())

    # Cited evidence words (lowercased).
    cited_words: set[str] = set()
    for eid in markers:
        cited_words |= set(token_boundary.findall(evidence_map.get(eid, "")))

    # If sentence has entities, require all entities in cited evidence.
    if entities:
        return all(ent in cited_words for ent in entities)

    # No entities: check substantive words against cited evidence.
    substantives = {w for w in words if len(w) >= 4 and w not in _STOPWORDS}
    if not substantives:
        return True
    return substantives.issubset(cited_words)


def _sentences_with_markers(answer: str) -> list[str]:
    """Split into sentences, attaching leading markers to the prior sentence.

    Models often write `Sentence one. [E1] Sentence two. [E2]`. A plain split
    leaves [E1] at the start of sentence two, so sentence one looks unmarked
    and is stripped. Leading markers belong to the sentence before them.
    """

    sentence_split = re.compile(r"(?<=[.!?])\s+|\n+")
    leading = re.compile(r"^((?:\[E\d+\]\s*)+)")
    raw = [p.strip() for p in sentence_split.split(answer) if p.strip()]
    sentences: list[str] = []
    for part in raw:
        match = leading.match(part)
        if match and sentences:
            sentences[-1] = f"{sentences[-1]} {match.group(1).strip()}"
            rest = part[match.end() :].strip()
            if rest:
                sentences.append(rest)
            continue
        sentences.append(part)
    return sentences


def parse_evidence_markers(answer: str, fused: list[dict[str, Any]]) -> tuple[str, int]:
    """Parse [E1], [E2] markers from the LLM answer and verify each sentence.

    Returns the validated answer and the number of sentences stripped.
    Uses token-boundary matching (regex \\b), not substring.
    """

    if not fused:
        return answer, 0

    token_boundary = re.compile(r"\b\w+\b")
    marker_re = re.compile(r"\[E(\d+)\]")

    sentences = _sentences_with_markers(answer)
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
