"""MongoDB queries for the `users` collection. No business logic (Rule
R-48 layer 3) - app/auth/service.py owns the OAuth exchange logic and
calls these functions.

Added in Phase 4 as a gap-fill: Blueprint 2.3 never defined a `users`
collection schema, but Blueprint 2.5's OAuth flow requires one
("create or update user in MongoDB"). Logged in CHANGELOG this
session rather than silently introduced.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, TypedDict

from app.database.mongodb import get_users_collection

# Single workspace per deployment in v1 (Blueprint 1.2 non-goals -
# Knowledge Spaces multi-tenancy is DEBT-001, deferred to v2). Every
# user gets this fixed workspace_id until that lands.
DEFAULT_WORKSPACE_ID = "default"


class UserRecord(TypedDict):
    google_sub: str
    email: str
    name: str
    workspace_id: str
    created_at: datetime
    last_login_at: datetime


async def upsert_user_from_google(
    *, google_sub: str, email: str, name: str
) -> UserRecord:
    """Create the user on first login, or update email/name/
    last_login_at on every subsequent login. google_sub (Google's
    stable per-account ID) is the natural key - never email, since
    email addresses can change on the Google account itself.
    """

    collection = get_users_collection()
    now = datetime.now(UTC)

    existing: dict[str, Any] | None = await collection.find_one_and_update(
        {"google_sub": google_sub},
        {
            "$set": {
                "email": email,
                "name": name,
                "last_login_at": now,
            },
            "$setOnInsert": {
                "google_sub": google_sub,
                "workspace_id": DEFAULT_WORKSPACE_ID,
                "created_at": now,
            },
        },
        upsert=True,
        return_document=True,
    )
    assert existing is not None  # upsert=True + return_document=True guarantees this
    return UserRecord(
        google_sub=existing["google_sub"],
        email=existing["email"],
        name=existing["name"],
        workspace_id=existing["workspace_id"],
        created_at=existing["created_at"],
        last_login_at=existing["last_login_at"],
    )


async def find_user_name_by_google_sub(google_sub: str) -> str:
    """Return the display name stored for a Google user, or an empty string."""

    if not google_sub:
        return ""
    existing = await get_users_collection().find_one(
        {"google_sub": google_sub}, {"name": 1}
    )
    if not existing:
        return ""
    return str(existing.get("name") or "")


async def find_linked_entity_by_google_sub(google_sub: str) -> str:
    """Return the graph Entity canonical name linked to a Google user, or ""."""

    if not google_sub:
        return ""
    existing = await get_users_collection().find_one(
        {"google_sub": google_sub}, {"entity_canonical_name": 1}
    )
    if not existing:
        return ""
    return str(existing.get("entity_canonical_name") or "")


async def ensure_indexes() -> None:
    """Unique index on google_sub - prevents two user documents ever
    representing the same Google account (e.g. under a race between
    two concurrent first-logins). Call once on app startup, same
    pattern as Neo4j constraint creation in app/database/neo4j.py."""

    await get_users_collection().create_index("google_sub", unique=True)
