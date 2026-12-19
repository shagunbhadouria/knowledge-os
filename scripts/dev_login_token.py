"""Dev-only login token for a chosen demo person (Group C2).

Prints one OmniRAG access token for the person with the given email, so two
different top-3 contributors can approve a document from the terminal.

Refuses to run when NODE_ENV=production.

Usage (from the project root):
    .venv/bin/python scripts/dev_login_token.py --email priya@omnirag.local

If the email is not in the local users collection, pass --name to create the
local demo user first:
    .venv/bin/python scripts/dev_login_token.py \\
        --email sam@omnirag.local --name "Sam Wilson"

If `.env` uses Docker service names (`mongodb`), add the host address:
    MONGODB_URI='mongodb://localhost:27017/omnirag?directConnection=true' \\
        .venv/bin/python scripts/dev_login_token.py --email priya@omnirag.local
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import re
import sys
from typing import Any

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.auth.jwt_service import _issue_access_token  # noqa: E402
from app.auth.repository import upsert_user_from_google  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.database.mongodb import close_client, get_users_collection  # noqa: E402


def _is_production() -> bool:
    settings = get_settings()
    return (
        os.environ.get("NODE_ENV", "").lower() == "production"
        or str(settings.node_env).lower() == "production"
    )


async def _find_or_create_user(email: str, name: str | None) -> dict[str, Any]:
    collection = get_users_collection()
    user = await collection.find_one({"email": email})
    if user is not None:
        return dict(user)
    if not name:
        raise ValueError(
            f"No local user has email {email}. "
            'Pass --name "Full Name" to create a local demo user.'
        )
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    await upsert_user_from_google(google_sub=f"{slug}-local", email=email, name=name)
    created = await collection.find_one({"email": email})
    if created is None:
        raise RuntimeError(f"Could not create local user for {email}.")
    return dict(created)


async def token_for_email(email: str, name: str | None) -> str:
    try:
        user = await _find_or_create_user(email.strip().lower(), name)
    finally:
        await close_client()
    return _issue_access_token(
        user_id=str(user["google_sub"]),
        workspace_id=str(user.get("workspace_id", "default")),
        email=str(user["email"]),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Print a dev login token for a demo person's email."
    )
    parser.add_argument("--email", required=True, help="Demo person's email.")
    parser.add_argument(
        "--name",
        default=None,
        help="Create the local user with this name when the email is unknown.",
    )
    args = parser.parse_args()

    if _is_production():
        print(
            "ERROR: dev login tokens are disabled when NODE_ENV=production.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        # Keep startup log lines off stdout so the output is only the token.
        with contextlib.redirect_stdout(sys.stderr):
            token = asyncio.run(token_for_email(args.email, args.name))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)

    print(token)


if __name__ == "__main__":
    main()
