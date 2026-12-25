"""Committed eval corpus fingerprint and graph verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.database.neo4j import get_driver
from neo4j import AsyncDriver

FINGERPRINT_PATH = (
    Path(__file__).resolve().parents[1]
    / "tests"
    / "data"
    / "eval_corpus_fingerprint.json"
)

_COUNT_QUERY = (
    "MATCH (n) WHERE NOT n:Keepalive " "RETURN labels(n)[0] AS label, count(*) AS count"
)

# One fixed Cypher query per id prefix; ids are a bound parameter (R-54).
_EXISTENCE_QUERIES: dict[str, str] = {
    "concept": "MATCH (n:Concept) WHERE n.name IN $values RETURN n.name AS value",
    "decision": "MATCH (n:Decision) WHERE n.uid IN $values RETURN n.uid AS value",
    "source": (
        "MATCH (n:Source) WHERE n.external_id IN $values RETURN n.external_id AS value"
    ),
}


class CorpusMismatchError(RuntimeError):
    """The live graph does not match the committed eval corpus."""


def load_corpus_fingerprint() -> dict[str, Any]:
    """Load the committed node counts and expected-answer node ids."""

    with FINGERPRINT_PATH.open(encoding="utf-8") as handle:
        raw: Any = json.load(handle)
    if not isinstance(raw, dict):
        raise CorpusMismatchError("corpus fingerprint is not a JSON object")
    counts = raw.get("node_counts")
    expected = raw.get("expected_node_ids")
    if not isinstance(counts, dict) or not isinstance(expected, list):
        raise CorpusMismatchError("corpus fingerprint is missing required fields")
    return {
        "node_counts": {str(key): int(value) for key, value in counts.items()},
        "expected_node_ids": [str(item) for item in expected],
    }


async def live_node_counts(driver: AsyncDriver | None = None) -> dict[str, int]:
    """Return the live node count for each first label in the graph."""

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(_COUNT_QUERY)
        rows = await result.data()
    counts: dict[str, int] = {}
    for row in rows:
        label = row.get("label")
        count = row.get("count")
        if label == "Keepalive":
            continue
        if isinstance(label, str) and isinstance(count, int):
            counts[label] = count
    return counts


async def _existing_ids(driver: AsyncDriver, ids: set[str]) -> set[str]:
    grouped: dict[str, list[str]] = {}
    for node_id in ids:
        prefix, sep, value = node_id.partition(":")
        if sep and value and prefix in _EXISTENCE_QUERIES:
            grouped.setdefault(prefix, []).append(value)
    existing: set[str] = set()
    if not grouped:
        return existing
    async with driver.session() as session:
        for prefix, values in grouped.items():
            result = await session.run(_EXISTENCE_QUERIES[prefix], values=values)
            for row in await result.data():
                raw_value: Any = row.get("value")
                if isinstance(raw_value, str):
                    existing.add(f"{prefix}:{raw_value}")
    return existing


async def verify_corpus(
    driver: AsyncDriver | None = None,
    *,
    fingerprint: dict[str, Any] | None = None,
) -> None:
    """Refuse to continue unless the live graph matches the fingerprint."""

    expected = fingerprint or load_corpus_fingerprint()
    driver = driver or get_driver()
    counts = await live_node_counts(driver)
    expected_counts = expected["node_counts"]
    if counts != expected_counts:
        raise CorpusMismatchError(
            "corpus node counts do not match the committed fingerprint: "
            f"live={counts} expected={expected_counts}"
        )
    expected_ids = {str(node_id) for node_id in expected["expected_node_ids"]}
    existing = await _existing_ids(driver, expected_ids)
    missing = sorted(expected_ids - existing)
    if missing:
        raise CorpusMismatchError(f"corpus is missing expected-answer nodes: {missing}")


__all__ = [
    "CorpusMismatchError",
    "live_node_counts",
    "load_corpus_fingerprint",
    "verify_corpus",
]
