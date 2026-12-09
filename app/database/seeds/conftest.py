"""Shared fixtures for app/database/seeds/ unit tests.

No real MongoDB here -- the seeds tests verify orchestration logic
(ordering, counts, which Cypher runs when) against a mocked Neo4j
driver only. The MongoDB embedding calls (DEBT-008) are patched out
globally for the whole app/database/seeds package so run_seed() never
tries to reach a live MongoDB in the CI quality-gate stage.
"""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.fixture(autouse=True)
def _patch_mongodb_embeddings(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[None, None, None]:
    """Swap the MongoDB embeddings-collection getter for a MagicMock so
    run_seed()'s DEBT-008 embedding loop (and any other MongoDB read
    under app/database/seeds/) runs entirely in-process without a live
    MongoDB. The find_one returns None so insert_embedding is always
    attempted -- but insert_embedding is ALSO patched below, so it only
    ever calls the mock, never the real collection.

    Scope: autouse at the package level (this conftest.py sits under
    app/database/seeds/). Not autouse at project root -- integration
    tests under tests/ must reach the real MongoDB container.
    """

    fake_collection = MagicMock()
    fake_collection.find_one = AsyncMock(return_value=None)
    _insert_result = MagicMock()
    _insert_result.inserted_id = MagicMock()
    fake_collection.insert_one = AsyncMock(return_value=_insert_result)

    monkeypatch.setattr(
        "app.database.mongo_repository.get_embeddings_collection",
        lambda: fake_collection,
    )
    monkeypatch.setattr(
        "app.database.mongo_repository.get_raw_events_collection",
        lambda: fake_collection,
    )
    yield
