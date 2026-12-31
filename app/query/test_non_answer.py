"""A non-answer must abstain; markers after punctuation must not be lost."""

from __future__ import annotations

from typing import Any

from app.query.answer import build_answer
from app.shared.constants import ZERO_EVIDENCE_MESSAGE


def _source(node_id: str, text: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "node_type": "Source",
        "text": text,
        "properties": {"content_preview": text},
    }


OTHER = _source("source:file:css:1", "CSS header tags define page headings.")
HEADER = _source(
    "source:file:css:2",
    "Common values: Pixel value: 36px width: 105px border: none;",
)


def test_not_mentioned_answer_has_zero_confidence_and_no_citations() -> None:
    payload = build_answer(
        fused=[OTHER, HEADER],
        query_type="FACTUAL",
        agents_used=["retrieval-hybrid"],
        llm_answer="The provided evidence does not mention header tags. [E1]",
    )

    assert payload["answer"] == ZERO_EVIDENCE_MESSAGE
    assert payload["confidence"] == 0.0
    assert payload["citations"] == []


def test_fully_stripped_llm_answer_does_not_paste_raw_source() -> None:
    payload = build_answer(
        fused=[HEADER],
        query_type="FACTUAL",
        agents_used=["retrieval-hybrid"],
        llm_answer="The sky is green today. [E1]",
    )

    assert payload["answer"] == ZERO_EVIDENCE_MESSAGE
    assert payload["confidence"] == 0.0
    assert "Common values" not in payload["answer"]
    assert payload["citations"] == []


def test_marker_after_sentence_punctuation_keeps_its_sentence() -> None:
    payload = build_answer(
        fused=[OTHER, HEADER],
        query_type="FACTUAL",
        agents_used=["retrieval-hybrid"],
        llm_answer=(
            "CSS header tags define page headings. [E1] "
            "CSS header tags define page headings. [E1]"
        ),
    )

    assert "CSS header tags define page headings." in payload["answer"]
    assert payload["answer"].count("CSS header tags") == 2
    assert payload["answer_stripped_count"] == 0
