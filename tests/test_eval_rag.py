"""Unit tests for the eval harness (Step 1).

Uses a fake retriever so no DB/LLM is required. Asserts the P@3 maths
and the other reported metrics.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

# Make scripts/ importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.eval_rag import run_eval
from tests.data.eval_queries import EvalQuery


def _make_payload(retrieved_ids: list[str], answer: str = "answer") -> dict[str, Any]:
    return {
        "fused_results": [{"id": rid} for rid in retrieved_ids],
        "answer": answer,
        "guard": {"claims_checked": 2, "claims_rejected": 0},
    }


@pytest.mark.asyncio
async def test_p3_maths_with_fake_retriever() -> None:
    # Fake retriever returns predetermined top-3 ids.
    async def fake_retriever(question: str) -> dict[str, Any]:
        if question == "q1":
            return _make_payload(["a", "b", "c"])
        if question == "q2":
            return _make_payload(["x", "y", "z"])
        return _make_payload([])

    eval_set = [
        EvalQuery(question="q1", group="answerable", expected_node_ids=["a", "b"]),
        EvalQuery(question="q2", group="answerable", expected_node_ids=["a"]),
    ]

    report = await run_eval(fake_retriever, eval_set=eval_set)

    # q1: hits a,b in top3 = 2/3; q2: hits 0/3 (a not in [x,y,z])
    # macro average = (2/3 + 0) / 2 = 1/3
    assert report.precision_at_3 == round(1 / 3, 4)
    assert report.n_answerable == 2
    assert report.n_unanswerable == 0


@pytest.mark.asyncio
async def test_abstention_rate_with_fake_retriever() -> None:
    from app.shared.constants import ZERO_EVIDENCE_MESSAGE

    async def fake_retriever(question: str) -> dict[str, Any]:
        if question == "unans":
            return _make_payload([], answer=ZERO_EVIDENCE_MESSAGE)
        return _make_payload(["a"], answer="yes")

    eval_set = [
        EvalQuery(question="ans", group="answerable", expected_node_ids=["a"]),
        EvalQuery(question="unans", group="unanswerable"),
    ]

    report = await run_eval(fake_retriever, eval_set=eval_set)
    assert report.abstention_rate == 1.0


@pytest.mark.asyncio
async def test_guard_strip_rate_with_fake_retriever() -> None:
    async def fake_retriever(question: str) -> dict[str, Any]:
        return {
            "fused_results": [{"id": "a"}],
            "answer": "answer",
            "guard": {"claims_checked": 4, "claims_rejected": 1},
        }

    eval_set = [
        EvalQuery(question="q", group="answerable", expected_node_ids=["a"]),
    ]

    report = await run_eval(fake_retriever, eval_set=eval_set)
    assert report.guard_strip_rate == 0.25


@pytest.mark.asyncio
async def test_web_fallback_is_separate_bucket() -> None:
    async def fake_retriever(question: str) -> dict[str, Any]:
        if question == "web":
            return {
                "fused_results": [],
                "answer": "web answer",
                "answer_mode": "web_fallback",
                "guard": {"claims_checked": 2, "claims_rejected": 1},
            }
        return _make_payload(["a"])

    eval_set = [
        EvalQuery(question="web", group="answerable", expected_node_ids=["a"]),
        EvalQuery(question="grounded", group="answerable", expected_node_ids=["a"]),
    ]

    report = await run_eval(fake_retriever, eval_set=eval_set)

    assert report.n_web_fallback == 1
    assert report.precision_at_3 == round(1 / 3, 4)
    assert report.guard_strip_rate == 0.0


@pytest.mark.asyncio
async def test_p95_latency_with_fake_retriever() -> None:
    async def fake_retriever(question: str) -> dict[str, Any]:
        return _make_payload(["a"])

    eval_set = [
        EvalQuery(question=f"q{i}", group="answerable", expected_node_ids=["a"])
        for i in range(5)
    ]

    report = await run_eval(fake_retriever, eval_set=eval_set)
    assert report.p95_latency_ms >= 0.0
    assert report.n_answerable == 5
