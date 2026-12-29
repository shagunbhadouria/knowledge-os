"""Eval harness: call process_query() directly and report trustworthy metrics.

Blueprint 5.1: rate limiting is config-driven. This script imports
process_query directly (not via HTTP), so the 30/min rate limit does not
apply when RATE_LIMIT_ENABLED=false in dev.

Usage (dev, no rate limit):
    RATE_LIMIT_ENABLED=false .venv/bin/python scripts/eval_rag.py

Usage (production default, rate limit active):
    .venv/bin/python scripts/eval_rag.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

# Ensure project root is on sys.path so `app.*` imports work
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.query.service import process_query
from app.shared.constants import ZERO_EVIDENCE_MESSAGE
from tests.data.eval_queries import ALL_QUERIES, EvalQuery

from scripts.eval_corpus import (
    CorpusMismatchError,
    live_node_counts,
    load_corpus_fingerprint,
    verify_corpus,
)

# Cypher used to count live corpus nodes for the baseline report. Kept as a
# module-level constant so the long string stays within the line limit.
CORPUS_COUNT_QUERY = (
    "MATCH (n) WHERE n:Concept OR n:Decision OR n:Source RETURN count(n) AS c"
)

# ---------------------------------------------------------------------------
# Metrics dataclasses
# ---------------------------------------------------------------------------


@dataclass
class QueryResult:
    query: EvalQuery
    retrieved_ids: list[str]  # top-3 fused result node ids
    answer: str
    guard_rejected: int  # number of claims rejected by guard
    guard_total: int  # total claims checked by guard
    latency_ms: float  # end-to-end latency
    retrieval_latency_ms: float = 0.0  # retrieval-only latency
    answer_mode: str = "graph"


@dataclass
class EvalReport:
    n_answerable: int
    n_unanswerable: int
    precision_at_3: float  # average over answerable queries only
    abstention_rate: float  # fraction of unanswerable with ZERO_EVIDENCE
    guard_strip_rate: float  # total rejected / total claims (grounded only)
    p95_latency_ms: float
    p50_latency_ms: float = 0.0  # end-to-end p50
    p50_retrieval_latency_ms: float = 0.0  # retrieval p50
    p95_retrieval_latency_ms: float = 0.0  # retrieval p95
    n_web_fallback: int = 0  # separate bucket, excluded from grounded metrics
    per_query: list[QueryResult] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _top3_ids(fused: list[dict[str, Any]]) -> list[str]:
    """Return the node ids of the top-3 fused results, or [] when fewer."""
    from app.retrieval.results import item_id

    ids: list[str] = []
    for item in fused[:3]:
        try:
            ids.append(item_id(item))
        except Exception:
            continue
    return ids


def _is_abstention(answer: str) -> bool:
    """True when the answer is the zero-evidence message."""
    return answer.strip() == ZERO_EVIDENCE_MESSAGE.strip()


# ---------------------------------------------------------------------------
# Core eval runner
# ---------------------------------------------------------------------------


async def _run_one(
    query: EvalQuery, retriever: Callable[[str], Awaitable[dict[str, Any]]]
) -> QueryResult:
    """Run one query through the retriever and compute per-query metrics."""
    start = time.perf_counter()
    payload = await retriever(query.question)
    latency = (time.perf_counter() - start) * 1000.0

    fused = payload.get("fused_results") or []
    retrieved_ids = _top3_ids(fused)

    answer = payload.get("answer", "")
    guard = payload.get("guard", {})
    guard_rejected = guard.get("claims_rejected", 0) if isinstance(guard, dict) else 0
    guard_total = guard.get("claims_checked", 0) if isinstance(guard, dict) else 0
    retrieval_latency_ms = payload.get("retrieval_latency_ms", 0.0) or 0.0
    if not isinstance(retrieval_latency_ms, int | float):
        retrieval_latency_ms = 0.0

    return QueryResult(
        query=query,
        retrieved_ids=retrieved_ids,
        answer=answer,
        guard_rejected=guard_rejected,
        guard_total=guard_total,
        latency_ms=latency,
        retrieval_latency_ms=float(retrieval_latency_ms),
        answer_mode=str(payload.get("answer_mode", "graph")),
    )


async def run_eval(
    retriever: Callable[[str], Awaitable[dict[str, Any]]],
    eval_set: list[EvalQuery] | None = None,
) -> EvalReport:
    """Run the full eval harness against the given retriever."""
    if eval_set is None:
        eval_set = ALL_QUERIES

    n_answerable = sum(1 for q in eval_set if q.group == "answerable")
    n_unanswerable = sum(1 for q in eval_set if q.group == "unanswerable")

    results: list[QueryResult] = []
    answerable_results: list[QueryResult] = []
    unanswerable_results: list[QueryResult] = []

    # Warm-up query before measuring (not counted in metrics).
    if eval_set:
        await _run_one(eval_set[0], retriever)

    for q in eval_set:
        r = await _run_one(q, retriever)
        results.append(r)
        if q.group == "answerable":
            answerable_results.append(r)
        else:
            unanswerable_results.append(r)

    web_results = [r for r in results if r.answer_mode == "web_fallback"]
    grounded = [r for r in results if r.answer_mode != "web_fallback"]
    grounded_answerable = [
        r for r in answerable_results if r.answer_mode != "web_fallback"
    ]
    grounded_unanswerable = [
        r for r in unanswerable_results if r.answer_mode != "web_fallback"
    ]

    # Precision@3: average over grounded answerable queries only.
    p3_sum = 0.0
    for r in grounded_answerable:
        expected = (
            set(r.query.expected_node_ids) if r.query.expected_node_ids else set()
        )
        if expected:
            hits = sum(1 for rid in r.retrieved_ids if rid in expected)
            p3_sum += hits / 3.0
        else:
            p3_sum += 0.0
    precision_at_3 = p3_sum / len(grounded_answerable) if grounded_answerable else 0.0

    # Abstention rate over grounded unanswerable queries only.
    abstained = sum(1 for r in grounded_unanswerable if _is_abstention(r.answer))
    abstention_rate = (
        abstained / len(grounded_unanswerable) if grounded_unanswerable else 0.0
    )

    # Guard strip rate over grounded queries only (web fallback is separate).
    total_rejected = sum(r.guard_rejected for r in grounded)
    total_checked = sum(r.guard_total for r in grounded)
    guard_strip_rate = total_rejected / total_checked if total_checked else 0.0

    # p50/p95 latency: nearest-rank approximation
    latencies = sorted(r.latency_ms for r in results)
    retrieval_latencies = sorted(r.retrieval_latency_ms for r in results)
    n = len(latencies)
    if n == 0:
        p50 = 0.0
        p95 = 0.0
        p50_ret = 0.0
        p95_ret = 0.0
    else:

        def _nearest_rank(vals: list[float], pct: float) -> float:
            idx = math.ceil(pct * n)
            idx = max(1, min(idx, n))
            return vals[idx - 1]

        p50 = _nearest_rank(latencies, 0.50)
        p95 = _nearest_rank(latencies, 0.95)
        p50_ret = _nearest_rank(retrieval_latencies, 0.50)
        p95_ret = _nearest_rank(retrieval_latencies, 0.95)

    report = EvalReport(
        n_answerable=n_answerable,
        n_unanswerable=n_unanswerable,
        precision_at_3=round(precision_at_3, 4),
        abstention_rate=round(abstention_rate, 4),
        guard_strip_rate=round(guard_strip_rate, 4),
        p95_latency_ms=round(p95, 2),
        p50_latency_ms=round(p50, 2),
        p50_retrieval_latency_ms=round(p50_ret, 2),
        p95_retrieval_latency_ms=round(p95_ret, 2),
        n_web_fallback=len(web_results),
        per_query=results,
    )
    return report


def _print_report(report: EvalReport) -> None:
    """Print a markdown-friendly report to stdout."""
    lines: list[str] = []
    lines.append(f"# OmniRAG Eval Report — {date.today().isoformat()}")
    lines.append("")
    lines.append(
        f"- Queries answered: {report.n_answerable} answerable + "
        f"{report.n_unanswerable} unanswerable"
    )
    lines.append(f"- Precision@3 (answerable only): {report.precision_at_3}")
    lines.append(f"- Abstention rate (unanswerable): {report.abstention_rate}")
    lines.append(f"- Guard strip rate (grounded only): {report.guard_strip_rate}")
    lines.append(f"- p50 retrieval latency: {report.p50_retrieval_latency_ms} ms")
    lines.append(f"- p95 retrieval latency: {report.p95_retrieval_latency_ms} ms")
    lines.append(f"- p50 end-to-end latency: {report.p50_latency_ms} ms")
    lines.append(f"- p95 end-to-end latency: {report.p95_latency_ms} ms")
    lines.append(f"- Web fallback answers (separate bucket): {report.n_web_fallback}")
    lines.append("")
    lines.append("## Per-query detail")
    lines.append("")
    for r in report.per_query:
        expected_set = (
            set(r.query.expected_node_ids) if r.query.expected_node_ids else set()
        )
        hits = (
            sum(1 for rid in r.retrieved_ids if rid in expected_set)
            if expected_set
            else 0
        )
        expected_count = (
            len(r.query.expected_node_ids) if r.query.expected_node_ids else 0
        )
        ans = r.answer[:60] + ("..." if len(r.answer) > 60 else "")
        lines.append(
            f"- **{r.query.question}** ({r.query.group}, {r.answer_mode}) "
            f"→ P@3 hits={hits}/{expected_count if expected_count else 0}"
            f"latency={r.latency_ms:.1f}ms rlat={r.retrieval_latency_ms:.1f}ms"
            f"answer={ans}",
        )
    lines.append("")
    lines.append("---")
    print("\n".join(lines))


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


async def _retriever(question: str) -> dict[str, Any]:
    return await process_query(question)


def default_baseline_path(today: date | None = None) -> str:
    """Return today's snapshot path so older baselines are not overwritten."""
    day = today or date.today()
    return f"docs/EVAL_BASELINE_{day.isoformat()}.md"


def _write_baseline(
    *,
    report: EvalReport,
    corpus_size: int,
    baseline_path: str,
) -> None:
    """Write the eval report to the requested baseline path."""

    Path(baseline_path).parent.mkdir(parents=True, exist_ok=True)
    baseline_lines: list[str] = [
        "# OmniRAG Eval Baseline",
        "",
        f"**Date:** {date.today().isoformat()}  ",
        f"**Corpus size:** {corpus_size} nodes (live count)",
        "",
        "## Metrics",
        "",
        f"- **Precision@3:** {report.precision_at_3:.4f}",
        f"- **Abstention rate (grounded unanswerable):** {report.abstention_rate}",
        f"- **Guard strip rate (grounded only):** {report.guard_strip_rate}",
        f"- **p50 end-to-end latency:** {report.p50_latency_ms} ms",
        f"- **p50 retrieval latency:** {report.p50_retrieval_latency_ms} ms",
        f"- **p95 end-to-end latency:** {report.p95_latency_ms} ms",
        f"- **p95 retrieval latency:** {report.p95_retrieval_latency_ms} ms",
        f"- **Web fallback answers (separate bucket):** {report.n_web_fallback}",
        "",
        "## Precision@3 explanation",
        "",
        "Precision@3 measures the fraction of top-3 retrieved nodes that match",
        "the expected answer node IDs. A result with 'hits=1/2' means 1 of",
        "3 retrieved nodes matched 1 of 2 expected answer nodes. A hit occurs",
        "when a retrieved node ID is in the query's expected_node_ids list.",
        "",
        "## Per-query detail",
        "",
    ]
    for r in report.per_query:
        expected_set = (
            set(r.query.expected_node_ids) if r.query.expected_node_ids else set()
        )
        hits = (
            sum(1 for rid in r.retrieved_ids if rid in expected_set)
            if expected_set
            else 0
        )
        expected_count = (
            len(r.query.expected_node_ids) if r.query.expected_node_ids else 0
        )
        ans = r.answer[:40] + ("..." if len(r.answer) > 40 else "")
        baseline_lines.append(
            f"- **{r.query.question}** ({r.query.group}, {r.answer_mode}): "
            f"P@3 hits={hits}/{expected_count if expected_count else 0}"
            f"latency={r.latency_ms:.1f}ms rlat={r.retrieval_latency_ms:.1f}ms, "
            f"answer={ans}",
        )
    Path(baseline_path).write_text("\n".join(baseline_lines) + "\n")
    print(f"\nBaseline written to {baseline_path}")


async def _run(args: argparse.Namespace) -> int:
    # Suppress knowledge-gap logging during eval to avoid mutating the corpus.
    import app.retrieval as _retrieval_mod
    from app.database.neo4j import close_driver, get_driver

    async def _noop_gap(*args: Any, **kwargs: Any) -> None:
        return None

    _retrieval_mod._log_knowledge_gap = _noop_gap

    driver = get_driver()
    try:
        await verify_corpus(driver)
        counts = await live_node_counts(driver)
    except CorpusMismatchError as exc:
        print(f"Refusing to run eval: {exc}")
        await close_driver()
        return 1

    eval_set = ALL_QUERIES
    if args.queries is not None:
        eval_set = ALL_QUERIES[: args.queries]
    report = await run_eval(_retriever, eval_set=eval_set)
    _print_report(report)
    print(f"Corpus counts: {json.dumps(counts, sort_keys=True)}")

    if args.baseline is None:
        print("Dry run: no baseline written. Pass --baseline PATH to write.")
        await close_driver()
        return 0

    corpus_size = sum(
        counts.get(label, 0) for label in ("Concept", "Decision", "Source")
    )
    _write_baseline(
        report=report, corpus_size=corpus_size, baseline_path=str(args.baseline)
    )
    await close_driver()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="OmniRAG eval harness")
    parser.add_argument(
        "--baseline",
        metavar="PATH",
        default=default_baseline_path(),
        help="Path to write baseline markdown (defaults to today's dated file).",
    )
    parser.add_argument(
        "--queries",
        metavar="N",
        type=int,
        default=None,
        help="Limit number of queries to run (default: all)",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))


__all__ = [
    "CorpusMismatchError",
    "default_baseline_path",
    "live_node_counts",
    "load_corpus_fingerprint",
    "run_eval",
    "verify_corpus",
]


if __name__ == "__main__":
    main()
