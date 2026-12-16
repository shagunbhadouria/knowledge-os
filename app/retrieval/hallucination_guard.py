"""Deterministic hallucination guard for Phase 7b (Blueprint 8.5).

Every generated claim is cross-referenced against the retrieved nodes before
it is returned. The guard is deterministic: no LLM, no network.

The previous version had two holes. It split the answer on newlines, so one
paragraph counted as one claim; and it accepted a claim when any 4+ letter
word matched any stored fact, so "The team decided that Oracle will replace
Neo4j" passed against a node about a team wiki.

Now a claim is a sentence, and every named entity in it (a capitalised proper
noun, an ALL-CAPS token, or a token with a digit) must appear in one single
cited node. A claim with no entity falls back to its substantive words and
needs all of them in that same node.
"""

from __future__ import annotations

import re
from typing import Any

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+.-]*")

_STOPWORDS = frozenset(
    "the and for with that this from will was were are has have had not but "
    "into about when what why how they their there then than also been being "
    "used our you its can could would should may might must does did do is of "
    "to in on at by as an a it be or if so we i based".split()
)


def _sentences(answer: str) -> list[str]:
    """Sentence-level claims, newlines included as boundaries."""

    return [part.strip() for part in _SENTENCE_SPLIT.split(answer) if part.strip()]


def _entities(sentence: str) -> list[str]:
    """Named entities in one claim: proper nouns, ALL-CAPS and numeric tokens.

    The first token of the sentence is skipped unless it is ALL-CAPS or holds
    a digit: English capitalises it whatever the word is ("Based ..."), so
    including it would reject ordinary sentences for no reason.
    """

    tokens = [token.strip(".,;:!?()[]") for token in _TOKEN.findall(sentence)]
    tokens = [token for token in tokens if token]
    entities: list[str] = []
    for index, token in enumerate(tokens):
        proper = token[0].isupper() and not token.isupper() and len(token) >= 2
        shouted = token.isupper() and len(token) >= 2
        numeric = any(char.isdigit() for char in token)
        if not (proper or shouted or numeric):
            continue
        if index == 0 and proper and not numeric:
            continue
        entities.append(token)
    return entities


def _node_corpus(node: dict[str, Any]) -> str:
    """Every string property of one retrieved node, lowercased, as one text."""

    props = node.get("properties")
    bag = props if isinstance(props, dict) else node
    parts: list[str] = []
    for value in bag.values():
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            parts.extend(item for item in value if isinstance(item, str))
    text = node.get("text")
    if isinstance(text, str):
        parts.append(text)
    return " ".join(parts).lower()


def _terms(sentence: str) -> list[str]:
    """What a claim must have supported: its entities, else its long words."""

    entities = _entities(sentence)
    if entities:
        return [entity.lower() for entity in entities]
    terms: list[str] = []
    for raw in _TOKEN.findall(sentence):
        token = raw.strip(".,;:!?()[]")
        if len(token) >= 4 and token.lower() not in _STOPWORDS:
            terms.append(token.lower())
    return terms


def _supported(sentence: str, corpora: list[str]) -> bool:
    """True when one single node contains every term of the claim."""

    terms = _terms(sentence)
    if not terms:
        return True
    return any(all(term in corpus for term in terms) for corpus in corpora)


def check_claims(
    claims: list[str],
    source_nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Cross-reference each claim against the source nodes.

    Returns supported, rejected and support_ratio.
    """

    corpora = [_node_corpus(node) for node in source_nodes]
    supported: list[str] = []
    rejected: list[str] = []
    for claim in claims:
        if not claim.strip():
            continue
        (supported if _supported(claim, corpora) else rejected).append(claim)

    total = len(supported) + len(rejected)
    return {
        "supported": supported,
        "rejected": rejected,
        "support_ratio": round(len(supported) / total, 3) if total else 1.0,
    }


def guard_answer(
    answer: str,
    source_nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Guard a full answer, returning it with rejected sentences removed."""

    claims = _sentences(answer)
    result = check_claims(claims, source_nodes)
    rejected = set(result["rejected"])
    kept = [claim for claim in claims if claim not in rejected]

    return {
        "original_answer": answer,
        "filtered_answer": "\n".join(kept),
        "supported": result["supported"],
        "rejected": result["rejected"],
        "support_ratio": result["support_ratio"],
    }


__all__ = ["check_claims", "guard_answer"]
