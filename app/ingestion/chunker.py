"""Sentence-aware text chunker (Blueprint 8.2).

400-token windows with 50-token overlap, split only at sentence
boundaries. Pure functions, no I/O. Token counts are estimated from
word counts (see APPROX_TOKENS_PER_WORD in constants.py).
"""

from __future__ import annotations

import re

from app.shared.constants import (
    APPROX_TOKENS_PER_WORD,
    CHUNK_OVERLAP_TOKENS,
    CHUNK_SIZE_TOKENS,
)

# Split after . ! ? followed by whitespace, or at blank lines. Good
# enough for lecture notes / docs; not a full NLP sentence segmenter.
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+|\n{2,}")


def estimate_tokens(text: str) -> int:
    """Estimate token count from whitespace-separated words."""

    return round(len(text.split()) * APPROX_TOKENS_PER_WORD)


def split_sentences(text: str) -> list[str]:
    """Split text into non-empty sentences, whitespace-normalised."""

    parts = _SENTENCE_BOUNDARY.split(text)
    return [" ".join(p.split()) for p in parts if p and p.strip()]


def _hard_split(sentence: str, max_tokens: int) -> list[str]:
    """Break a single over-long 'sentence' (no punctuation, e.g. a table
    dump) on word boundaries so no chunk can exceed the window."""

    max_words = max(1, int(max_tokens / APPROX_TOKENS_PER_WORD))
    words = sentence.split()
    return [" ".join(words[i : i + max_words]) for i in range(0, len(words), max_words)]


def _overlap_tail(sentences: list[str], overlap_tokens: int) -> list[str]:
    """Trailing sentences of the finished chunk worth carrying into the
    next one, up to overlap_tokens. Always leaves at least one sentence
    out of the tail so the next chunk makes forward progress."""

    tail: list[str] = []
    total = 0
    for sentence in reversed(sentences[1:]):
        cost = estimate_tokens(sentence)
        if total + cost > overlap_tokens:
            break
        tail.insert(0, sentence)
        total += cost
    return tail


def chunk_text(
    text: str,
    *,
    chunk_tokens: int = CHUNK_SIZE_TOKENS,
    overlap_tokens: int = CHUNK_OVERLAP_TOKENS,
) -> list[str]:
    """Return overlapping, sentence-aligned chunks of `text`.

    Empty/whitespace-only input returns []. Text that fits in one
    window returns a single chunk. Overlap guarantees a concept that
    straddles a boundary appears whole in at least one chunk.
    """

    sentences: list[str] = []
    for sentence in split_sentences(text):
        if estimate_tokens(sentence) > chunk_tokens:
            sentences.extend(_hard_split(sentence, chunk_tokens))
        else:
            sentences.append(sentence)

    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for sentence in sentences:
        cost = estimate_tokens(sentence)
        if current and current_tokens + cost > chunk_tokens:
            chunks.append(" ".join(current))
            current = _overlap_tail(current, overlap_tokens)
            current_tokens = sum(estimate_tokens(s) for s in current)
        current.append(sentence)
        current_tokens += cost
    if current:
        chunks.append(" ".join(current))
    return chunks
