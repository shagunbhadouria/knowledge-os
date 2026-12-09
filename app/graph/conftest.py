"""Shared fixtures for app/graph/ unit tests.

The graph writer (app/graph/writer.py) now writes concept embeddings
into MongoDB as part of its normal unit-test code path (DEBT-008).
Those calls must never reach a real MongoDB during the CI quality-gate
stage, so this autouse fixture patches the embeddings collection getter
globally for the whole app/graph/ package.

Scope: autouse under app/graph/. Not autouse at project root --
integration tests under tests/ must be able to reach the real MongoDB
container.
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
    writer.py's embedding loop runs entirely in-process without a live
    MongoDB.

    find_one returns None (no existing embedding) so insert_embedding is
    always attempted -- but insert_embedding is ALSO patched below, so it
    only ever calls the mock, never the real collection.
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
    yield
