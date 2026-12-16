"""OAuth exchange business logic (Rule R-48 layer 2). Route handlers
call this; this calls Authlib (external), the user repository
(MongoDB), and the JWT service (Redis + crypto). No Cypher, no direct
MongoDB queries, no direct Redis calls - those all stay in their own
modules per the module dependency rules.
"""

from __future__ import annotations

from typing import Any

from authlib.integrations.httpx_client import AsyncOAuth2Client

from app.auth.jwt_service import TokenPair, issue_token_pair
from app.auth.repository import upsert_user_from_google
from app.config import get_settings
from app.shared.errors import InvalidOAuthCodeError
from app.shared.logger import get_logger

logger = get_logger(__name__)


def _allowed_values(settings: Any, *attr_names: str) -> list[str]:
    """Collect comma-separated allowlist entries from any of the
    supported settings attributes (empty/missing -> [])."""

    values: list[str] = []
    for attr in attr_names:
        raw = getattr(settings, attr, "") or ""
        values.extend(
            item.strip().lower() for item in str(raw).split(",") if item.strip()
        )
    return values


def _enforce_allowlist(email: str) -> None:
    """Raise UnauthorizedError when an email/domain allowlist is configured
    and the signing-in email is not on it.

    An empty allowlist allows all in development (backward compatible).
    In production it is refused: an empty allowlist there means any Google
    account on the internet can sign in, which is not a safe default.
    """

    from app.shared.errors import UnauthorizedError

    settings = get_settings()
    allowed_emails = _allowed_values(
        settings, "allowed_emails", "google_allowed_emails"
    )
    allowed_domains = _allowed_values(
        settings, "allowed_domains", "google_allowed_domains"
    )
    if not allowed_emails and not allowed_domains:
        if str(getattr(settings, "node_env", "")).lower() == "production":
            raise UnauthorizedError(
                "Sign-in is disabled until ALLOWED_EMAILS or ALLOWED_DOMAINS " "is set."
            )
        return

    normalized_email = email.strip().lower()
    domain = normalized_email.rsplit("@", 1)[-1] if "@" in normalized_email else ""
    if normalized_email in allowed_emails:
        return
    if domain and domain in allowed_domains:
        return
    raise UnauthorizedError("Email address is not allowed to sign in.")


# Verified live against Google's current OpenID Connect Discovery
# document (https://accounts.google.com/.well-known/openid-configuration)
# this session (Rule R-61/R-62) rather than assumed from training
# data - Google has changed these paths historically (v1 -> v2 -> v3
# userinfo variants).
_GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_GOOGLE_USERINFO_ENDPOINT = "https://openidconnect.googleapis.com/v1/userinfo"


async def exchange_google_code(code: str) -> TokenPair:
    """Exchange a Google OAuth authorization code for an OmniRAG
    access + refresh token pair.

    Flow (Blueprint 2.5): authorization code -> Google token endpoint
    -> Google access token -> Google userinfo endpoint -> profile ->
    create-or-update user in MongoDB -> issue OmniRAG JWT pair.

    Raises InvalidOAuthCodeError (400) for any failure in this chain -
    expired code, revoked code, network failure talking to Google,
    missing profile fields. All of these are the client's problem
    (retry the OAuth flow), never a 500 - Blueprint 2.4 documents
    INVALID_OAUTH_CODE as the only error code for this endpoint.
    """

    settings = get_settings()
    client = AsyncOAuth2Client(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        redirect_uri=settings.google_redirect_uri,
    )

    try:
        async with client:
            await client.fetch_token(_GOOGLE_TOKEN_ENDPOINT, code=code)
            response = await client.get(_GOOGLE_USERINFO_ENDPOINT)
            response.raise_for_status()
            profile = response.json()

        google_sub = profile["sub"]
        email = profile["email"]
        name = profile.get("name", email)
    except Exception as exc:
        logger.warning("auth.google_exchange_failed", error=str(exc))
        raise InvalidOAuthCodeError(
            "Google OAuth code exchange failed. Request a new code and retry."
        ) from exc

    _enforce_allowlist(email)

    user = await upsert_user_from_google(google_sub=google_sub, email=email, name=name)
    logger.info("auth.google_login", user_email=user["email"])

    return await issue_token_pair(
        user_id=user["google_sub"],
        workspace_id=user["workspace_id"],
        email=user["email"],
        name=user["name"],
    )
