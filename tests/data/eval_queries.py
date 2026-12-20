"""Labelled evaluation set for the OmniRAG RAG pipeline (Step 1).

Two groups:
- ANSWERABLE: queries whose answer lives in the ingested corpus. Each entry
  lists the node ids (as produced by `app.retrieval.results.item_id`, e.g.
  ``concept:JWT``, ``decision:<uid>``, ``source:<external_id>``) that contain
  the answer. Precision@3 is computed against this list.
- UNANSWERABLE: queries with no source in the corpus. The expected behaviour
  is abstention (the zero-evidence message), not citations.

Expected node ids are the nodes whose stored text directly answers the
question, chosen from the corpus contents (not from retrieval output).
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class EvalQuery:
    """One labelled query for the eval harness."""

    question: str
    group: str  # "answerable" or "unanswerable"
    expected_node_ids: list[str] = field(default_factory=list)


ANSWERABLE: list[EvalQuery] = [
    EvalQuery(
        question="What auth method replaced session cookies?",
        group="answerable",
        expected_node_ids=[
            "decision:34f52508ebdb54b788fbc799a3117d8c",
            "decision:8be25ab8642d5bf796ed892e79b3a308",
        ],
    ),
    EvalQuery(
        question="What messaging system did we choose over Kafka?",
        group="answerable",
        expected_node_ids=[
            "decision:71fe9f10730a525e8c76311e7ebc624c",
            "concept:NATS",
        ],
    ),
    EvalQuery(
        question="What billing alerts were moved to Slack notifications?",
        group="answerable",
        expected_node_ids=[
            "decision:6f8a012476c15ed097a3d8d4eeaa05ea",
            "concept:Slack notifications",
        ],
    ),
    EvalQuery(
        question="What caching system is mentioned for the deployment pipeline?",
        group="answerable",
        expected_node_ids=["concept:Redis"],
    ),
    EvalQuery(
        question="What auth change moved us to Google OAuth 2.0?",
        group="answerable",
        expected_node_ids=[
            "decision:7f58f8e302015e6aa007edad50320a5d",
            "source:seed-pr-203",
        ],
    ),
    EvalQuery(
        question="What queue system replaced Kafka for billing?",
        group="answerable",
        expected_node_ids=[
            "decision:71fe9f10730a525e8c76311e7ebc624c",
            "concept:NATS",
        ],
    ),
]

UNANSWERABLE: list[EvalQuery] = [
    EvalQuery(question="Who is Arjun Mehta?", group="unanswerable"),
    EvalQuery(question="What is the capital of France?", group="unanswerable"),
    EvalQuery(question="Who won the 2026 Super Bowl?", group="unanswerable"),
    EvalQuery(question="What is the meaning of life?", group="unanswerable"),
]

ALL_QUERIES: list[EvalQuery] = ANSWERABLE + UNANSWERABLE
