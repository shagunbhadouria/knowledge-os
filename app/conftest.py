"""Shared fixtures for app/ unit tests.

Scoped deliberately to app/ (via pytest's directory-based conftest.py
resolution), NOT the project root and NOT tests/ - the tests/
directory is exclusively real-service integration tests (see
tests/conftest.py's own docstring), and an autouse fake-Redis fixture
placed at the project root would silently swap the real Redis client
under those tests too, defeating the entire point of an integration
test without any visible error - just a fake client quietly answering
every call as if it were real infrastructure.

Not autouse: several app/ unit tests never touch Redis at all and
should not pay for (or accidentally depend on) a fixture they never
asked for. Opt in explicitly via `_fake_redis` as a test/fixture
parameter.
"""

from __future__ import annotations

from collections.abc import Generator

import fakeredis.aioredis
import pytest

from app.ingestion.testing_support import FakeRawEventsCollection


@pytest.fixture
def _fake_redis() -> Generator[None, None, None]:
    """Swap the process-wide Redis singleton (app/database/redis.py)
    for an in-memory fake for the duration of one test, then restore
    it to None (the same reset-to-None pattern
    app/database/test_database.py already uses for its own
    real-Redis tests, applied here to a fake client instead)."""

    from app.database import redis as redis_module

    redis_module._client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield
    redis_module._client = None


@pytest.fixture
def _raw_events(monkeypatch: pytest.MonkeyPatch) -> FakeRawEventsCollection:
    """Swap the raw_events collection used by
    app/database/mongo_repository.py for an in-memory fake (with the
    unique external_id index emulated). Opt-in, like _fake_redis. Yields
    the fake so tests can inspect/seed stored documents directly."""

    fake = FakeRawEventsCollection()
    monkeypatch.setattr(
        "app.database.mongo_repository.get_raw_events_collection", lambda: fake
    )
    return fake
