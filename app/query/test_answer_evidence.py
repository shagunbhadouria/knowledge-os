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


def test_everyday_shared_words_do_not_cite_an_unrelated_record() -> None:
    """Both records say "decided" and "because"; only one answers the question."""

    slack = (
        "We decided to move billing alerts from email to Slack "
        "because finance kept missing the emails."
    )
    other = (
        "We decided to switch auth from server sessions to JWT "
        "because cookies kept breaking on mobile."
    )
    result = build_answer(
        fused=[_node("source:slack:1", slack), _node("source:github:1", other)],
        query_type="CAUSAL",
        agents_used=[],
        llm_answer="Because finance kept missing the emails.",
    )
    assert [c["source_id"] for c in result["citations"]] == ["source:slack:1"]
    assert result["confidence_breakdown"]["source_count"] == 1


def test_contradiction_penalty_lowers_confidence_and_source_count() -> None:
    source = _node("source:slack:payments", "we use PostgreSQL for payments")
    concept = {
        "id": "concept:payments",
        "text": "payments",
        "properties": {"contradiction_count": 1},
    }
    result = build_answer(
        fused=[concept, source],
        query_type="FACTUAL",
        agents_used=[],
        llm_answer="we use PostgreSQL for payments",
    )

    assert result["confidence_breakdown"]["source_count"] == 1
    assert result["confidence_breakdown"]["contradiction_penalty"] == 0.15
    assert result["confidence"] == 0.45
    agreed = build_answer(
        fused=[source],
        query_type="FACTUAL",
        agents_used=[],
        llm_answer="we use PostgreSQL for payments",
    )
    assert agreed["confidence"] == 0.6
    assert result["confidence"] < agreed["confidence"]


def test_two_records_that_both_back_the_answer_are_both_cited() -> None:
    result = build_answer(
        fused=[
            _node("source:a", "NATS replaced Kafka for the billing queue."),
            _node("source:b", "Kafka was too heavy for the billing queue."),
        ],
        query_type="CAUSAL",
        agents_used=[],
        llm_answer=(
            "NATS replaced Kafka because Kafka was too heavy for the billing queue."
        ),
    )
    assert {c["source_id"] for c in result["citations"]} == {"source:a", "source:b"}
