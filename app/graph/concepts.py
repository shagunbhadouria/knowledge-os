"""Concept extraction for one event.

Prefers explicit metadata, then LLM extraction from the content, then a
deterministic rule-based fallback. File formats, filenames, branch names
and generic words are rejected in both paths. Source metadata such as
repo, channel and filename is never used as a concept: those names are
not topics, and they caused junk expertise (UI2, PDF, DOCX, and so on).
"""

from __future__ import annotations

import re

from app.config import get_settings
from app.graph.concept_terms import COMMON_WORDS, FILE_FORMATS, TECHNOLOGY_TERMS
from app.shared.event_schema import UnifiedEvent
from app.shared.llm_client import LLMUnavailableError, chat_completion

_VOWELS = frozenset("aeiouy")
# A token is a word, an identifier or a file name. Dots only count inside
# a name (`notes_os.pdf`), so a sentence-ending dot is not part of it.
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+#-]*(?:\.[A-Za-z0-9_+#-]+)*")
# A branch name like `fix/UI-2` or `feature/phase12` tokenizes to parts
# such as `UI-2` or `phase12`: letters followed by digits.
_BRANCH_RE = re.compile(r"^[A-Za-z]{2,}[-_]?\d+$")
_WORD_RE = re.compile(r"[A-Za-z0-9+#-]+")
# Bare numbers and CSS values (`1`, `255`, `105px`, `36px`, `2rem`, `50%`)
# are data in a document, not topics. PDF extraction exposes many of them.
_NUMERIC_OR_CSS_VALUE = re.compile(
    r"^\d+(?:\.\d+)?(?:px|em|rem|%|vh|vw|vmin|vmax|pt|pc|cm|mm|in|ex|ch|"
    r"s|ms|deg|rad|grad|turn|fr)?$",
    re.IGNORECASE,
)

_LLM_SYSTEM_PROMPT = (
    "Extract the key technical concepts or topics from the user text. "
    'Reply with JSON only: a list of short strings, e.g. ["authentication", '
    '"JWT"]. Do not return file formats (such as PDF or DOCX), filenames, '
    "branch names, repo or channel names, or generic words. Return only "
    "technical concepts and topics that appear in the text."
)


def _is_filename_or_format(token: str) -> bool:
    """True for `pdf`, `PDF`, `notes_os.pdf` and path-shaped tokens."""

    if "/" in token or "\\" in token:
        return True
    lowered = token.lower()
    if lowered in FILE_FORMATS:
        return True
    stem, dot, ext = lowered.rpartition(".")
    return bool(dot and stem and ext in FILE_FORMATS)


def _is_branch_like(token: str) -> bool:
    """True for branch-name parts such as `UI2`, `UI-2` or `phase12`."""

    return _BRANCH_RE.match(token) is not None


def is_junk_concept(name: str) -> bool:
    """True when a candidate is a file name, branch, format or generic phrase."""

    stripped = name.strip()
    if not stripped:
        return True
    if stripped.lower() in TECHNOLOGY_TERMS:
        return False
    if _NUMERIC_OR_CSS_VALUE.match(stripped):
        return True
    if _is_filename_or_format(stripped) or _is_branch_like(stripped):
        return True
    words = _WORD_RE.findall(stripped)
    if not words:
        return True
    return all(
        word.lower() in COMMON_WORDS or _is_filename_or_format(word) for word in words
    )


def _is_identifier_shaped(token: str) -> bool:
    """Whether a token looks like a name, an acronym or an API token.

    A sentence-start capital (`Query`) is ordinary prose, not an acronym.
    """

    if _NUMERIC_OR_CSS_VALUE.match(token):
        return False
    if any(character.isdigit() for character in token):
        return True
    if any(character in "_+#." or character == "-" for character in token):
        return True
    letters = [character for character in token if character.isalpha()]
    if not letters:
        return False
    if token.isupper():
        return 2 <= len(token) <= 6
    if any(character.isupper() for character in token[1:]):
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
                {"role": "system", "content": _LLM_SYSTEM_PROMPT},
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
    ordinary English words, file formats, filenames, branch names and
    generic words. `we switched to jwt and redis for login` gives `jwt`,
    `redis`; small talk gives nothing.
    """

    result: list[str] = []
    for token in _TOKEN_RE.findall(content):
        lowered = token.lower()
        if lowered not in TECHNOLOGY_TERMS:
            if lowered in COMMON_WORDS or _is_inflected_verb(lowered):
                continue
            if is_junk_concept(token) or not _is_identifier_shaped(token):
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
    unique_topics: list[str] = []
    for topic in topics:
        if topic and topic not in unique_topics and not is_junk_concept(topic):
            unique_topics.append(topic)
    return unique_topics
