"""Regression test: extractive answers must not include unsupported boilerplate."""

from __future__ import annotations

from app.query.answer import build_answer


def _source_node(text: str) -> dict[str, object]:
    return {
        "id": "source:test-1",
        "node_type": "Source",
        "text": text,
        "properties": {"content_preview": text},
    }


def test_extractive_answer_has_no_rejected_boilerplate() -> None:
    text = "We chose NATS for the billing queue because Kafka was too heavy."
    payload = build_answer(
        fused=[_source_node(text)],
        query_type="FACTUAL",
        agents_used=[],
        llm_answer=None,
    )
    assert payload["guard"]["claims_rejected"] == 0
    assert payload["guard"]["claims_checked"] >= 1
    assert "Based on the knowledge graph" not in payload["answer"]
