"""Tests for app/ingestion/chunker.py (Blueprint 8.2)."""

from __future__ import annotations

from app.ingestion.chunker import chunk_text, estimate_tokens, split_sentences
from app.shared.constants import CHUNK_SIZE_TOKENS


def _sentences(count: int, words: int = 12) -> str:
    return " ".join(
        " ".join(f"w{i}x{j}" for j in range(words)) + "." for i in range(count)
    )


def test_empty_and_whitespace_input_returns_no_chunks() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n\n  ") == []


def test_short_text_is_a_single_chunk() -> None:
    assert chunk_text("Dynamic programming caches subproblems.") == [
        "Dynamic programming caches subproblems."
    ]


def test_long_text_splits_and_no_chunk_exceeds_window() -> None:
    chunks = chunk_text(_sentences(200))
    assert len(chunks) > 1
    assert all(estimate_tokens(c) <= CHUNK_SIZE_TOKENS for c in chunks)


def test_chunks_end_on_sentence_boundaries() -> None:
    for chunk in chunk_text(_sentences(200)):
        assert chunk.endswith(".")


def test_consecutive_chunks_overlap() -> None:
    chunks = chunk_text(_sentences(200))
    for earlier, later in zip(chunks, chunks[1:], strict=False):
        last_sentence = split_sentences(earlier)[-1]
        assert last_sentence in later


def test_every_sentence_survives_chunking() -> None:
    text = _sentences(150)
    joined = " ".join(chunk_text(text))
    for sentence in split_sentences(text):
        assert sentence in joined


def test_single_overlong_sentence_is_hard_split_not_dropped() -> None:
    giant = " ".join(f"tok{i}" for i in range(2000))  # no punctuation
    chunks = chunk_text(giant)
    assert len(chunks) > 1
    assert all(estimate_tokens(c) <= CHUNK_SIZE_TOKENS for c in chunks)
    assert " ".join(chunks).split().count("tok1999") >= 1


def test_chunking_always_makes_forward_progress() -> None:
    # One-sentence-per-chunk case: overlap must not loop forever.
    sentence = " ".join(f"a{i}" for i in range(250)) + "."
    chunks = chunk_text(f"{sentence} {sentence} {sentence}")
    assert 3 <= len(chunks) <= 6
