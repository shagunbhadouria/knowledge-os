"""Concept extraction for one event.

Prefers explicit metadata, then LLM extraction from the content, then a
deterministic rule-based fallback, then the source's structured topical
field (repo/channel/filename).
"""

from __future__ import annotations

import re

from app.config import get_settings
from app.graph.concept_terms import COMMON_WORDS, TECHNOLOGY_TERMS
from app.shared.event_schema import UnifiedEvent
from app.shared.llm_client import LLMUnavailableError, chat_completion

_VOWELS = frozenset("aeiouy")
# A token is a word, an identifier or a file name. Dots only count inside
# a name (`notes_os.pdf`), so a sentence-ending dot is not part of it.
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+#-]*(?:\.[A-Za-z0-9_+#-]+)*")


def _is_identifier_shaped(token: str) -> bool:
    """Whether a token looks like a name, an acronym or a file/API token."""

    if any(character.isdigit() for character in token):
        return True
    if any(character in "_+#." or character == "-" for character in token):
        return True
    letters = [character for character in token if character.isalpha()]
    if not letters:
        return False
    if any(character.isupper() for character in token):
        return True
    # A short vowelless word is an acronym (jwt, dns, grpc), not prose.
    lowered = "".join(letters).lower()
    return 2 <= len(lowered) <= 5 and not (set(lowered) & _VOWELS)


def _is_inflected_verb(lowered: str) -> bool:
    """`switched`, `reviewing` and similar are prose, not topics."""

    return len(lowered) > 4 and (lowered.endswith("ed") or lowered.endswith("ing"))


def _parse_concept_reply(text: str) -> list[str]:
    """Parse a JSON array, or an object with concepts/topics/keywords."""

    import json

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\[.*\]", text, re.DOTALL)
        if match is None:
            return []
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(parsed, dict):
        for key in ("concepts", "topics", "keywords"):
            if isinstance(parsed.get(key), list):
                parsed = parsed[key]
                break
    if not isinstance(parsed, list):
        return []
    unique: list[str] = []
    for item in parsed:
        name = str(item).strip()
        if name and name not in unique:
            unique.append(name)
    return unique


async def _extract_concepts_via_llm(content: str) -> list[str]:
    """Ask the configured LLM for topics; [] when unavailable or unparsable."""

    settings = get_settings()
    if not settings.nvidia_api_key:
        return []
    try:
        completion = await chat_completion(
            model=settings.nvidia_model_fast,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Extract the key technical concepts or topics from the "
                        "user text. Reply with JSON only: a list of short "
                        'strings, e.g. ["authentication", "JWT"].'
                    ),
                },
                {"role": "user", "content": content[:1000]},
            ],
            max_tokens=120,
        )
    except LLMUnavailableError:
        return []
    return _parse_concept_reply(completion.text.strip())


def _extract_concepts_rule_based(content: str) -> list[str]:
    """Deterministic fallback used when the LLM is unavailable.

    Keeps identifier-shaped tokens and known technology terms, and drops
    ordinary English words, including inflected verbs. `we switched to
    jwt and redis for login` gives `jwt`, `redis`; small talk gives
    nothing. Length alone is not a signal: it let `switched` and
    `everyone` through.
    """

    result: list[str] = []
    for token in _TOKEN_RE.findall(content):
        lowered = token.lower()
        if lowered in COMMON_WORDS:
            continue
        if _is_inflected_verb(lowered) and lowered not in TECHNOLOGY_TERMS:
            continue
        if not (_is_identifier_shaped(token) or lowered in TECHNOLOGY_TERMS):
            continue
        if token not in result:
            result.append(token)
    return result


async def extract_concepts(event: UnifiedEvent, *, skip_llm: bool = False) -> list[str]:
    """Concepts this event is about, deduplicated, order preserved."""

    explicit = event.metadata.get("concepts")
    if isinstance(explicit, list):
        names = [str(item).strip() for item in explicit]
        unique = [
            name
            for index, name in enumerate(names)
            if name and name not in names[:index]
        ]
        if unique:
            return unique

    topics = [] if skip_llm else await _extract_concepts_via_llm(event.content)
    if not topics:
        topics = _extract_concepts_rule_based(event.content)
    if topics:
        unique_topics: list[str] = []
        for topic in topics:
            if topic and topic not in unique_topics:
                unique_topics.append(topic)
        if unique_topics:
            return unique_topics

    for key in ("repo", "channel", "filename", "file_name"):
        value = event.metadata.get(key)
        if isinstance(value, str) and value.strip():
            return [value.strip()]
    return []
