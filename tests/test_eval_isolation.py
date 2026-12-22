"""Safety tests for isolated eval and destructive integration cleanup."""

from __future__ import annotations

from typing import Any, cast

import pytest
from neo4j import AsyncDriver

DESTRUCTIVE_ENV = "OMNIRAG_ALLOW_DESTRUCTIVE_TESTS"


def test_destructive_guard_raises_without_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.conftest import require_destructive_tests_allowed

    monkeypatch.delenv(DESTRUCTIVE_ENV, raising=False)
    with pytest.raises(RuntimeError, match=DESTRUCTIVE_ENV):
        require_destructive_tests_allowed()


def test_destructive_guard_allows_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.conftest import require_destructive_tests_allowed

    monkeypatch.setenv(DESTRUCTIVE_ENV, "1")
    require_destructive_tests_allowed()


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _FakeSession:
    def __init__(
        self,
        counts: dict[str, int],
        existing_ids: set[str],
    ) -> None:
        self._counts = counts
        self._existing_ids = existing_ids

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def run(self, cypher: str, **params: Any) -> _FakeResult:
        if "count(*)" in cypher:
            return _FakeResult(
                [
                    {"label": label, "count": count}
                    for label, count in self._counts.items()
                ]
            )
        values = params.get("values", [])
        prefix = next(
            (
                name
                for label, name in (
                    ("Concept", "concept"),
                    ("Decision", "decision"),
                    ("Source", "source"),
                )
                if f":{label})" in cypher
            ),
            None,
        )
        rows = [
            {"value": value}
            for value in values
            if prefix is not None and f"{prefix}:{value}" in self._existing_ids
        ]
        return _FakeResult(rows)


class _FakeDriver:
    def __init__(self, counts: dict[str, int], existing_ids: set[str]) -> None:
        self._counts = counts
        self._existing_ids = existing_ids

    def session(self) -> _FakeSession:
        return _FakeSession(self._counts, self._existing_ids)


def _fingerprint() -> dict[str, Any]:
    from scripts.eval_rag import load_corpus_fingerprint

    return load_corpus_fingerprint()


@pytest.mark.asyncio
async def test_eval_refuses_on_empty_graph() -> None:
    from scripts.eval_rag import CorpusMismatchError, verify_corpus

    driver = cast(AsyncDriver, _FakeDriver({}, set()))
    with pytest.raises(CorpusMismatchError):
        await verify_corpus(driver)


@pytest.mark.asyncio
async def test_eval_refuses_on_extra_nodes() -> None:
    from scripts.eval_rag import CorpusMismatchError, verify_corpus

    fingerprint = _fingerprint()
    counts = dict(fingerprint["node_counts"])
    counts["Source"] = counts.get("Source", 0) + 1
    existing = set(fingerprint["expected_node_ids"])
    driver = cast(AsyncDriver, _FakeDriver(counts, existing))
    with pytest.raises(CorpusMismatchError, match="counts"):
        await verify_corpus(driver)


@pytest.mark.asyncio
async def test_eval_accepts_matching_corpus() -> None:
    from scripts.eval_rag import verify_corpus

    fingerprint = _fingerprint()
    driver = cast(
        AsyncDriver,
        _FakeDriver(
            dict(fingerprint["node_counts"]),
            set(fingerprint["expected_node_ids"]),
        ),
    )
    await verify_corpus(driver)
