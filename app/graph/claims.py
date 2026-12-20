"""Deterministic claim extraction from message text."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.graph.concept_terms import COMMON_WORDS

_SUBJECT = r"(?:we(?:['\u2019]re)?|the team)"
# "decided to" is an optional prefix: production events say "We decided to
# use X" / "We decided to move to X", and the decision marker lives in the
# same message. The negation side matches "no longer" in the same way.
_DECIDED = r"(?:decided to\s+)?"
_CHOICE = re.compile(
    rf"\b{_SUBJECT}\s+{_DECIDED}(?:now\s+)?(?:use|uses|using|moved to|"
    r"moving to|switched to|adopted|standardised on|standardized on|"
    r"run|runs)\s+([A-Za-z0-9][\w.+-]*)",
    re.IGNORECASE,
)
_NEGATED_CHOICE = re.compile(
    rf"\b{_SUBJECT}\s+{_DECIDED}(?:no longer use|no longer using|stopped "
    r"using|moved away from|moving away from)\s+([A-Za-z0-9][\w.+-]*)",
    re.IGNORECASE,
)
_OWNS = re.compile(
    r"\b([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)?)\s+(?:owns|maintains)\s+"
    r"([A-Za-z0-9][\w.#-]*)",
)
_OWNED_BY = re.compile(
    r"\b([A-Za-z0-9][\w.#-]*)\s+is\s+(?:owned|maintained)\s+by\s+"
    r"([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)?)"
)
_TOPIC = re.compile(r"\bfor\s+([A-Za-z][\w-]*)", re.IGNORECASE)


@dataclass(frozen=True)
class Claims:
    """What one message asserts, as structured values (never free text)."""

    choice: str | None = None
    negated_choice: str | None = None
    owner: str | None = None
    topic: str | None = None


def _claim_topic(text: str, choice_match: re.Match[str] | None) -> str | None:
    """The subject named after a choice, e.g. 'payments' in 'use X for payments'."""

    if choice_match is None:
        return None
    match = _TOPIC.search(text[choice_match.end() :])
    if match is None:
        return None
    topic = match.group(1)
    if topic.lower() in COMMON_WORDS:
        return None
    return topic


def extract_claims(text: str) -> Claims:
    """First choice/negation/ownership assertion in the text."""

    negated = _NEGATED_CHOICE.search(text)
    choice = _CHOICE.search(text)
    owns = _OWNS.search(text)
    owned_by = _OWNED_BY.search(text)
    return Claims(
        choice=choice.group(1) if choice else None,
        negated_choice=negated.group(1) if negated else None,
        owner=(owns.group(1) if owns else (owned_by.group(2) if owned_by else None)),
        topic=_claim_topic(text, choice),
    )


@dataclass(frozen=True)
class ContradictionFinding:
    contradiction_type: str
    description: str
    concept_names: list[str]
    source_ids: list[str]
    created: bool = False
    key: str = ""
    extra: dict[str, str] = field(default_factory=dict)
