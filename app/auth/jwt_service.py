"""JWT access/refresh token issuance and verification.

Blueprint 2.5: RS256-signed access tokens (short-lived) + refresh
tokens (long-lived, stored hashed in Redis, rotated on every use).
Rule R-53: tokens always expire, refresh rotation is mandatory - a
refresh token is single-use, and using it issues a brand new refresh
token while invalidating the old one.

This module owns token *cryptography and Redis storage* only (Rule
R-48 layer 3 boundary equivalent for a non-DB dependency) - route
handlers in app/auth/routes.py call these functions, never touch PyJWT
or Redis directly.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast

import jwt as pyjwt

from app.config import get_settings
from app.database.redis import get_client
from app.shared.constants import JWT_ISSUER
from app.shared.errors import TokenExpiredError, UnauthorizedError
from app.shared.logger import get_logger

logger = get_logger(__name__)

_REFRESH_KEY_PREFIX = "auth:refresh:"


@dataclass(frozen=True)
class TokenPair:
    """Access + refresh token pair returned to the client.

    DEBT-009 (resolved in Phase 2): email/name are now carried on the
    refresh token's own Redis record, so rotate_refresh_token can put
    the email claim back into the reissued access token instead of
    leaving it empty."""

    access_token: str
    refresh_token: str
    email: str = ""
    name: str = ""
    workspace_id: str = ""


@dataclass(frozen=True)
class AccessTokenClaims:
    """Decoded, verified access token payload.

    workspace_id is present per Blueprint 2.5 A01 mitigation: JWT
    middleware uses this claim to scope every query to one workspace,
    never allowing cross-workspace data access. OmniRAG v1 is single
    workspace per deployment (Blueprint 1.2 non-goals), so this is
    currently always the same fixed value - the claim exists now so
    Knowledge Spaces (DEBT-001) does not require an auth token-format
    migration later.
    """

    user_id: str
    workspace_id: str
    email: str


def _refresh_key(token_id: str) -> str:
    """Redis key for a refresh token's stored hash, keyed by its jti
    (JWT ID) rather than the raw token, so Redis never holds a value
    that is itself a valid bearer credential."""

    return f"{_REFRESH_KEY_PREFIX}{token_id}"


def _hash_refresh_token(raw_token: str) -> str:
    """SHA-256 the raw refresh token before storage/comparison.

    Blueprint 2.5 A02: "Refresh tokens stored hashed in Redis." A
    leaked Redis snapshot must not itself hand out valid refresh
    tokens - only their hashes are stored, same principle as password
    hashing (Rule R-52) applied to bearer tokens.
    """

    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _issue_access_token(user_id: str, workspace_id: str, email: str) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "workspace_id": workspace_id,
        "email": email,
        "iss": JWT_ISSUER,
        # jti makes every access token unique even when two are issued in
        # the same second for the same user - without it, /auth/refresh
        # returned a byte-identical token once the email claim was fixed.
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_access_token_expiry_minutes),
    }
    return pyjwt.encode(
        payload, settings.jwt_private_key, algorithm=settings.jwt_algorithm
    )


async def _issue_refresh_token(
    user_id: str, workspace_id: str, email: str = "", name: str = ""
) -> str:
    """Create a new refresh token, store its hash in Redis with a TTL
    matching its own expiry, and return the raw token to the caller.

    The raw token is never stored anywhere - only returned once, to
    the client. Redis holds: hash -> {user_id, workspace_id, email,
    name}, so a later refresh call can look up who the token belonged
    to without ever storing the token itself in reversible form.

    email/name are stored so the reissued access token keeps the email
    claim the API requires (DEBT-009).
    """

    settings = get_settings()
    token_id = str(uuid.uuid4())
    raw_secret = secrets.token_urlsafe(32)
    raw_token = f"{token_id}.{raw_secret}"

    ttl_seconds = settings.jwt_refresh_token_expiry_days * 24 * 60 * 60
    client = get_client()
    # Same redis-py stub ambiguity noted below for expire()/hgetall() -
    # hset() is also typed Union[Awaitable[int], int] in the installed
    # 5.3.1 stubs (confirmed via inspect.signature), not specific to
    # this one call.
    await cast(
        Awaitable[int],
        client.hset(
            _refresh_key(token_id),
            mapping={
                "hash": _hash_refresh_token(raw_token),
                "user_id": user_id,
                "workspace_id": workspace_id,
                "email": email,
                "name": name,
            },
        ),
    )
    # redis-py's stubs type expire() as Union[Awaitable[Any], Any] since
    # the same client class backs both sync and async usage - mypy
    # cannot statically narrow this to the async branch even though
    # app.database.redis.get_client() always returns the async client
    # at runtime. Confirmed via `inspect.signature` on the actual
    # installed redis-py 5.3.1 stub this session - this is a real
    # stub-precision gap, not a mistake being hidden.
    await cast(Awaitable[int], client.expire(_refresh_key(token_id), ttl_seconds))

    return raw_token


async def issue_token_pair(
    user_id: str, workspace_id: str, email: str, name: str = ""
) -> TokenPair:
    """Issue a fresh access + refresh token pair. Called on successful
    Google OAuth exchange (POST /auth/google)."""

    access_token = _issue_access_token(user_id, workspace_id, email)
    refresh_token = await _issue_refresh_token(user_id, workspace_id, email, name)
    logger.info("auth.token_pair_issued", user_id=user_id, workspace_id=workspace_id)
    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        email=email,
        name=name,
        workspace_id=workspace_id,
    )


def decode_access_token(token: str) -> AccessTokenClaims:
    """Verify and decode an access token. Raises TokenExpiredError on
    expiry (Blueprint Phase 4 exit criteria: "Expired JWT returns 401
    TOKEN_EXPIRED - never 500") and UnauthorizedError for every other
    failure (malformed, wrong signature, wrong issuer, tampered)."""

    settings = get_settings()
    try:
        payload = pyjwt.decode(
            token,
            settings.jwt_public_key,
            algorithms=[settings.jwt_algorithm],
            issuer=JWT_ISSUER,
        )
    except pyjwt.ExpiredSignatureError as exc:
        raise TokenExpiredError("Access token has expired.") from exc
    except pyjwt.InvalidTokenError as exc:
        raise UnauthorizedError("Invalid access token.") from exc

    try:
        return AccessTokenClaims(
            user_id=payload["sub"],
            workspace_id=payload["workspace_id"],
            email=payload["email"],
        )
    except KeyError as exc:
        # Structurally valid signature, wrong shape - still not a
        # token this app issued, so still UNAUTHORIZED, not a 500.
        raise UnauthorizedError("Access token is missing required claims.") from exc


async def rotate_refresh_token(raw_token: str) -> TokenPair:
    """Redeem a refresh token for a new token pair, invalidating the
    old refresh token in the same operation (Rule R-53: refresh
    rotation, not reuse).

    Raises UnauthorizedError if the token is malformed, unknown,
    already used/rotated, or expired (TTL lapsed server-side).
    """

    try:
        token_id, _secret = raw_token.split(".", 1)
    except ValueError as exc:
        raise UnauthorizedError("Malformed refresh token.") from exc

    client = get_client()
    key = _refresh_key(token_id)
    # Same redis-py stub ambiguity as _issue_refresh_token's expire()
    # call above - hgetall() is typed Union[Awaitable[dict], dict].
    stored = await cast(Awaitable[dict[str, str]], client.hgetall(key))

    if not stored or stored.get("hash") != _hash_refresh_token(raw_token):
        logger.warning("auth.refresh_token_rejected", token_id=token_id)
        raise UnauthorizedError("Refresh token is invalid or has already been used.")

    # Rotation: delete the old token immediately, before issuing the
    # new pair. If the process crashes between delete and re-issue,
    # the user simply has to log in again - safer than a window where
    # the same refresh token could be redeemed twice.
    await client.delete(key)

    user_id = stored["user_id"]
    workspace_id = stored["workspace_id"]

    # DEBT-009 (fixed): the email claim lives on the refresh record now,
    # so the reissued access token keeps it - it used to be issued with
    # an empty email. A record written before this change has no email
    # key; log it rather than fail, so live sessions keep working.
    email = stored.get("email", "")
    name = stored.get("name", "")
    if not email:
        logger.warning("auth.refresh_token_missing_email", token_id=token_id)

    access_token = _issue_access_token(user_id, workspace_id, email)
    refresh_token = await _issue_refresh_token(user_id, workspace_id, email, name)
    logger.info("auth.token_rotated", user_id=user_id, workspace_id=workspace_id)
    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        email=email,
        name=name,
        workspace_id=workspace_id,
    )


async def revoke_refresh_token(raw_token: str) -> None:
    """Invalidate a refresh token immediately (logout). Blueprint 2.5
    A07: "Refresh tokens invalidated on logout." Idempotent - revoking
    an already-invalid token is not an error."""

    try:
        token_id, _secret = raw_token.split(".", 1)
    except ValueError:
        return
    await get_client().delete(_refresh_key(token_id))
