"""Five-type message classifier: DECISION, QUESTION, SOLUTION, CONTEXT, NOISE.

Blueprint 8.1 defines the contract and, importantly, defines the fallback
first: "Rule-based: contains 'we decided', 'going with', 'agreed on' ->
DECISION. Contains '?' -> QUESTION. Short, no substance -> NOISE."

Rule R-95 says the non-AI fallback works BEFORE the AI version is built, so
`classify_rule_based` is a complete, standalone classifier — not a stub that
the LLM path is expected to replace. `classify_message` upgrades it with
NVIDIA Nemotron when a key is configured, and falls back on any failure
(no key, timeout, malformed JSON, unknown label). Every fallback is logged
with its reason (`classifier.fallback.rule_based`), because a silent
downgrade in classification quality would quietly change what the graph
records.

One deliberate asymmetry with the LLM: if the model returns NOISE while the
rules hit an explicit decision marker ("we decided", "going with"), the
DECISION is kept. Dropping an explicit decision is invisible data loss in
the graph; keeping it is a visible, reviewable false positive. The
disagreement is logged either way.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

import httpx2

from app.config import get_settings
from app.shared.constants import (
    CLASSIFIER_DECISION_PHRASES,
    CLASSIFIER_NOISE_MAX_WORDS,
    CLASSIFIER_NOISE_MIN_CHARS,
    CLASSIFIER_QUESTION_PHRASES,
    CLASSIFIER_RULE_CONFIDENCE,
    CLASSIFIER_SOLUTION_PHRASES,
    LLM_CLASSIFIER_MAX_TOKENS,
    MESSAGE_CLASSIFIER_MAX_CHARS,
)
from app.shared.event_schema import SourceType
from app.shared.llm_client import LLMUnavailableError, chat_completion
from app.shared.logger import get_logger

logger = get_logger(__name__)

_URL = re.compile(r"https?://\S+")
_WHITESPACE = re.compile(r"\s+")
_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)

_SYSTEM_PROMPT = (
    "You classify a single workplace or study-group message into exactly one "
    "of five types.\n"
    "DECISION: the message records a choice the group made or agreed on.\n"
    "QUESTION: the message asks for information and expects an answer.\n"
    "SOLUTION: the message explains how a problem was fixed or worked around.\n"
    "CONTEXT: background, status, description or discussion with no choice, "
    "question or fix.\n"
    "NOISE: greetings, acknowledgements, reactions, or content with no "
    "information.\n"
    "Reply with JSON only, no prose, exactly: "
    '{"message_type": "DECISION|QUESTION|SOLUTION|CONTEXT|NOISE", '
    '"confidence": <number between 0 and 1>}'
)


class MessageType(StrEnum):
    """Blueprint 2.3 / 8.1 five-type classifier output."""

    DECISION = "DECISION"
    QUESTION = "QUESTION"
    SOLUTION = "SOLUTION"
    CONTEXT = "CONTEXT"
    NOISE = "NOISE"


@dataclass(frozen=True)
class Classification:
    """Result plus provenance — which method produced it, and why.

    Provenance is not decoration: Phase 6b must record decision provenance,
    and "was this decision recognised by a model or by a phrase list" is the
    difference between evidence and a heuristic.
    """

    message_type: MessageType
    confidence: float
    method: Literal["rule_based", "llm"]
    model: str | None = None
    fallback_reason: str | None = None


def _normalise(text: str) -> str:
    """Strip URLs, collapse whitespace. URLs carry no classification signal
    and their path segments can contain '?' or decision-looking words."""

    return _WHITESPACE.sub(" ", _URL.sub(" ", text)).strip()


def _contains_any(text: str, phrases: tuple[str, ...]) -> str | None:
    """First matching phrase, or None. Returned for the log line so a rule
    hit can be audited without re-reading the content."""

    lowered = text.lower()
    for phrase in phrases:
        if phrase in lowered:
            return phrase
    return None


def _is_noise(text: str) -> bool:
    if len(text) < CLASSIFIER_NOISE_MIN_CHARS:
        return True
    return len(text.split()) <= CLASSIFIER_NOISE_MAX_WORDS


def classify_rule_based(text: str, *, source_type: SourceType) -> Classification:
    """The non-AI fallback (R-95). Deterministic, no I/O, fast.

    Order matters: NOISE first (a one-word message cannot be a decision even
    if the word is "decided"), then DECISION (the highest-value label: it is
    what creates a Decision node), then QUESTION, then SOLUTION, then
    CONTEXT. `source_type` is accepted because Blueprint 8.1 lists it as
    input; no rule currently differs by source, so it is not branched on —
    stated here rather than silently ignored.
    """

    del source_type  # documented above: no per-source rule yet
    cleaned = _normalise(text)

    if _is_noise(cleaned):
        return Classification(
            MessageType.NOISE, CLASSIFIER_RULE_CONFIDENCE["NOISE"], "rule_based"
        )

    if _contains_any(cleaned, CLASSIFIER_DECISION_PHRASES):
        return Classification(
            MessageType.DECISION, CLASSIFIER_RULE_CONFIDENCE["DECISION"], "rule_based"
        )

    if "?" in cleaned or _contains_any(cleaned, CLASSIFIER_QUESTION_PHRASES):
        return Classification(
            MessageType.QUESTION, CLASSIFIER_RULE_CONFIDENCE["QUESTION"], "rule_based"
        )

    if _contains_any(cleaned, CLASSIFIER_SOLUTION_PHRASES):
        return Classification(
            MessageType.SOLUTION, CLASSIFIER_RULE_CONFIDENCE["SOLUTION"], "rule_based"
        )

    return Classification(
        MessageType.CONTEXT, CLASSIFIER_RULE_CONFIDENCE["CONTEXT"], "rule_based"
    )


def _parse_llm_reply(raw: str) -> tuple[MessageType, float]:
    """Extract and validate the JSON contract. Raises LLMUnavailableError so
    the caller has exactly one failure path to fall back from."""

    match = _JSON_OBJECT.search(raw)
    if match is None:
        raise LLMUnavailableError("classifier reply contained no JSON object")
    try:
        payload = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise LLMUnavailableError("classifier reply was not valid JSON") from exc

    if not isinstance(payload, dict):
        raise LLMUnavailableError("classifier reply JSON was not an object")

    label = payload.get("message_type")
    if not isinstance(label, str) or label.upper() not in MessageType.__members__:
        raise LLMUnavailableError("classifier reply had an unknown message_type")

    # Confidence is required, not defaulted. Inventing 0.5 for a reply that
    # omitted it would store a fabricated number on a decision node, and the
    # label alone is cheap to re-derive via the rule layer.
    raw_confidence = payload.get("confidence")
    if not isinstance(raw_confidence, int | float) or isinstance(raw_confidence, bool):
        raise LLMUnavailableError(
            "classifier reply had a missing or non-numeric confidence"
        )

    return MessageType(label.upper()), min(1.0, max(0.0, float(raw_confidence)))


async def classify_message(
    text: str,
    *,
    source_type: SourceType,
    client: httpx2.AsyncClient | None = None,
    skip_llm: bool = False,
) -> Classification:
    """Classify one message, preferring the LLM and always able to finish.

    Never raises: the ingestion consumer cannot dead-letter every message
    because a provider is down, and Blueprint 8.1 promises a working
    fallback. The returned `method`/`fallback_reason` make the downgrade
    visible to the caller and to the graph.
    """

    rule_result = classify_rule_based(text, source_type=source_type)
    settings = get_settings()

    if skip_llm:
        logger.info(
            "classifier.fallback.rule_based",
            reason="privacy_ollama_unavailable",
            message_type=rule_result.message_type,
        )
        return Classification(
            message_type=rule_result.message_type,
            confidence=rule_result.confidence,
            method="rule_based",
            fallback_reason="privacy_ollama_unavailable",
        )

    if not settings.nvidia_api_key:
        logger.info(
            "classifier.fallback.rule_based",
            reason="no_api_key",
            message_type=rule_result.message_type,
        )
        return Classification(
            message_type=rule_result.message_type,
            confidence=rule_result.confidence,
            method="rule_based",
            fallback_reason="no_api_key",
        )

    try:
        completion = await chat_completion(
            model=settings.nvidia_model_fast,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"source_type: {source_type}\nmessage: "
                    f"{text[:MESSAGE_CLASSIFIER_MAX_CHARS]}",
                },
            ],
            max_tokens=LLM_CLASSIFIER_MAX_TOKENS,
            client=client,
        )
        message_type, confidence = _parse_llm_reply(completion.text)
    except LLMUnavailableError as exc:
        logger.warning(
            "classifier.fallback.rule_based",
            reason=str(exc),
            message_type=rule_result.message_type,
        )
        return Classification(
            message_type=rule_result.message_type,
            confidence=rule_result.confidence,
            method="rule_based",
            fallback_reason=str(exc),
        )

    if (
        message_type is MessageType.NOISE
        and rule_result.message_type is MessageType.DECISION
    ):
        logger.info(
            "classifier.disagreement_kept_rule",
            llm_type=message_type,
            rule_type=rule_result.message_type,
        )
        return Classification(
            message_type=rule_result.message_type,
            confidence=max(confidence, rule_result.confidence),
            method="llm",
            model=completion.model,
        )

    return Classification(
        message_type=message_type,
        confidence=confidence,
        method="llm",
        model=completion.model,
    )
