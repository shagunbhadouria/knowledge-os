"""Citations must back the answer, and confidence must not count concept names."""

from __future__ import annotations

from typing import Any

from app.query.answer import build_answer


def _node(node_id: str, text: str) -> dict[str, Any]:
    return {"id": node_id, "text": text, "properties": {"text": text}}


FUSED = [
    _node("concept:NATS", "NATS"),
    _node("concept:Kafka", "Kafka"),
    _node(
        "decision:aaa",
        "We chose NATS for the billing queue because Kafka was too heavy.",
    ),
    _node(
        "source:file:abc:0",
        "We chose NATS for the billing queue because Kafka was too heavy.",
    ),
    _node("decision:bbb", "We decided to move the payments service to MongoDB."),
]
ANSWER = "We chose NATS for the billing queue because Kafka was too heavy."


def test_unrelated_record_is_not_cited() -> None:
    result = build_answer(
        fused=FUSED, query_type="CAUSAL", agents_used=[], llm_answer=ANSWER
    )
    ids = {c["source_id"] for c in result["citations"]}
    assert ids == {"decision:aaa", "source:file:abc:0"}


def test_one_source_does_not_give_full_confidence() -> None:
    result = build_answer(
        fused=FUSED, query_type="CAUSAL", agents_used=[], llm_answer=ANSWER
    )
    assert result["confidence_breakdown"]["source_count"] == 1
    assert 0.5 <= result["confidence"] <= 0.7


def test_concept_only_answer_still_cites_and_is_not_certain() -> None:
    result = build_answer(
        fused=[_node("concept:NATS", "NATS")],
        query_type="FACTUAL",
        agents_used=[],
        llm_answer="NATS",
    )
    assert [c["source_id"] for c in result["citations"]] == ["concept:NATS"]
    assert result["confidence"] <= 0.7
