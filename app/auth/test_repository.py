"""Tests for app/auth/repository.py.

Mocked Motor collection object — no real MongoDB in Stage 1 CI, same
convention as app/database/test_mongo_repository.py.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from app.auth import repository


async def test_upsert_user_from_google_returns_the_upserted_document() -> None:
    now = datetime.now(UTC)
    collection = MagicMock()
    collection.find_one_and_update = AsyncMock(
        return_value={
            "google_sub": "sub-123",
            "email": "a@b.com",
            "name": "Alice",
            "workspace_id": "default",
            "created_at": now,
            "last_login_at": now,
        }
    )

    with patch.object(repository, "get_users_collection", return_value=collection):
        user = await repository.upsert_user_from_google(
            google_sub="sub-123", email="a@b.com", name="Alice"
        )

    assert user["google_sub"] == "sub-123"
    assert user["workspace_id"] == "default"


async def test_upsert_user_from_google_keys_on_google_sub_not_email() -> None:
    """The natural key must be Google's stable sub, never email -
    email addresses can change on the underlying Google account, sub
    never does."""

    collection = MagicMock()
    collection.find_one_and_update = AsyncMock(
        return_value={
            "google_sub": "sub-123",
            "email": "new-email@b.com",
            "name": "Alice",
            "workspace_id": "default",
            "created_at": datetime.now(UTC),
            "last_login_at": datetime.now(UTC),
        }
    )

    with patch.object(repository, "get_users_collection", return_value=collection):
        await repository.upsert_user_from_google(
            google_sub="sub-123", email="new-email@b.com", name="Alice"
        )

    call_args = collection.find_one_and_update.call_args
    query_filter = call_args.args[0]
    assert query_filter == {"google_sub": "sub-123"}


async def test_upsert_user_from_google_sets_email_and_name_on_every_call() -> None:
    """Login #2 with a changed display name must update it - $set,
    not $setOnInsert, for the mutable fields."""

    collection = MagicMock()
    collection.find_one_and_update = AsyncMock(
        return_value={
            "google_sub": "sub-123",
            "email": "a@b.com",
            "name": "Alice Updated",
            "workspace_id": "default",
            "created_at": datetime.now(UTC),
            "last_login_at": datetime.now(UTC),
        }
    )

    with patch.object(repository, "get_users_collection", return_value=collection):
        await repository.upsert_user_from_google(
            google_sub="sub-123", email="a@b.com", name="Alice Updated"
        )

    update_doc = collection.find_one_and_update.call_args.args[1]
    assert update_doc["$set"]["name"] == "Alice Updated"
    assert update_doc["$set"]["email"] == "a@b.com"
    assert "google_sub" not in update_doc["$set"]
    assert update_doc["$setOnInsert"]["google_sub"] == "sub-123"
    assert update_doc["$setOnInsert"]["workspace_id"] == repository.DEFAULT_WORKSPACE_ID


async def test_upsert_user_from_google_upserts_and_returns_document() -> None:
    collection = MagicMock()
    collection.find_one_and_update = AsyncMock(
        return_value={
            "google_sub": "sub-123",
            "email": "a@b.com",
            "name": "Alice",
            "workspace_id": "default",
            "created_at": datetime.now(UTC),
            "last_login_at": datetime.now(UTC),
        }
    )

    with patch.object(repository, "get_users_collection", return_value=collection):
        await repository.upsert_user_from_google(
            google_sub="sub-123", email="a@b.com", name="Alice"
        )

    kwargs = collection.find_one_and_update.call_args.kwargs
    assert kwargs["upsert"] is True
    assert kwargs["return_document"] is True


async def test_find_user_name_by_google_sub_returns_stored_name() -> None:
    collection = MagicMock()
    collection.find_one = AsyncMock(return_value={"name": "Priya Sharma"})

    with patch.object(repository, "get_users_collection", return_value=collection):
        name = await repository.find_user_name_by_google_sub("sub-123")

    assert name == "Priya Sharma"
    collection.find_one.assert_awaited_once_with(
        {"google_sub": "sub-123"}, {"name": 1}
    )


async def test_find_user_name_by_google_sub_returns_empty_when_missing() -> None:
    collection = MagicMock()
    collection.find_one = AsyncMock(return_value=None)

    with patch.object(repository, "get_users_collection", return_value=collection):
        name = await repository.find_user_name_by_google_sub("missing")

    assert name == ""


async def test_ensure_indexes_creates_unique_index_on_google_sub() -> None:
    collection = MagicMock()
    collection.create_index = AsyncMock()

    with patch.object(repository, "get_users_collection", return_value=collection):
        await repository.ensure_indexes()

    collection.create_index.assert_awaited_once_with("google_sub", unique=True)
