"""Tests for app/auth/jwt_service.py — real RS256 signing/verification
against an in-memory Redis (fakeredis), not mocks. Rule R-102: these
test actual behavior (tamper detection, single-use rotation,
expiry, revocation), not just that the functions ran without raising.

Uses the real JWT_PRIVATE_KEY/JWT_PUBLIC_KEY test keypair from the
root conftest.py fixture (Rule R-61/R-63: plain placeholder strings
cannot exercise RS256 signing at all - PyJWT fails on non-PEM input,
so a prior version of that fixture silently could never have run any
of these tests successfully).
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import fakeredis.aioredis
import jwt as pyjwt
import pytest

from app.auth import jwt_service
from app.config import get_settings
from app.database import redis as redis_module
from app.shared.constants import JWT_ISSUER
from app.shared.errors import TokenExpiredError, UnauthorizedError


@pytest.fixture(autouse=True)
def _fake_redis() -> Generator[None, None, None]:
    """Swap the process-wide Redis singleton for an in-memory fake for
    the duration of each test in this module, then restore it -
    consistent with app/database/test_database.py's `redis._client =
    None` reset pattern, but pointed at a fake client instead of
    requiring a live Redis just to prove JWT rotation logic."""

    redis_module._client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    yield
    redis_module._client = None


async def test_issued_access_token_decodes_to_the_same_claims() -> None:
    pair = await jwt_service.issue_token_pair("user-1", "default", "a@b.com", "Alice")

    claims = jwt_service.decode_access_token(pair.access_token)

    assert claims.user_id == "user-1"
    assert claims.workspace_id == "default"
    assert claims.email == "a@b.com"


async def test_tampered_access_token_is_rejected() -> None:
    pair = await jwt_service.issue_token_pair("user-1", "default", "a@b.com")
    last_four = pair.access_token[-4:]
    replacement = "0000" if last_four != "0000" else "1111"
    tampered = pair.access_token[:-4] + replacement

    with pytest.raises(UnauthorizedError):
        jwt_service.decode_access_token(tampered)


async def test_access_token_signed_with_wrong_key_is_rejected() -> None:
    """A token signed by a different private key must never verify
    against this app's public key - this is the actual security
    boundary RS256 exists to provide, not merely a shape check.

    Generates the "attacker" keypair via the cryptography library
    in-process rather than shelling out to openssl - avoids a blocking
    subprocess call inside an async test (ruff ASYNC221) and avoids
    adding a system-binary dependency to CI just for a test fixture,
    when cryptography is already a pinned Phase 4 dependency
    (transitively required by pyjwt's RS256 support) that can do this
    natively.
    """

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_private_key = other_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    now = datetime.now(UTC)
    forged = pyjwt.encode(
        {
            "sub": "attacker",
            "workspace_id": "default",
            "email": "x@y.com",
            "iss": JWT_ISSUER,
            "iat": now,
            "exp": now + timedelta(minutes=15),
        },
        other_private_key,
        algorithm="RS256",
    )

    with pytest.raises(UnauthorizedError):
        jwt_service.decode_access_token(forged)


async def test_expired_access_token_raises_token_expired_not_unauthorized() -> None:
    settings = get_settings()
    now = datetime.now(UTC)
    expired = pyjwt.encode(
        {
            "sub": "user-1",
            "workspace_id": "default",
            "email": "a@b.com",
            "iss": JWT_ISSUER,
            "iat": now - timedelta(minutes=20),
            "exp": now - timedelta(minutes=5),
        },
        settings.jwt_private_key,
        algorithm=settings.jwt_algorithm,
    )

    with pytest.raises(TokenExpiredError):
        jwt_service.decode_access_token(expired)


async def test_refresh_token_rotation_issues_new_pair_and_invalidates_old_one() -> None:
    pair = await jwt_service.issue_token_pair("user-1", "default", "a@b.com")

    rotated = await jwt_service.rotate_refresh_token(pair.refresh_token)

    assert rotated.refresh_token != pair.refresh_token
    assert rotated.access_token != pair.access_token
    # Rule R-53: refresh rotation - the old token must be single-use.
    with pytest.raises(UnauthorizedError):
        await jwt_service.rotate_refresh_token(pair.refresh_token)


async def test_rotated_access_token_keeps_the_email_claim() -> None:
    """DEBT-009: /auth/refresh used to reissue the access token with an
    empty email claim. The refresh record now carries email and name."""

    pair = await jwt_service.issue_token_pair("user-1", "default", "a@b.com", "Alice")

    rotated = await jwt_service.rotate_refresh_token(pair.refresh_token)
    claims = jwt_service.decode_access_token(rotated.access_token)

    assert claims.email == "a@b.com"
    assert rotated.email == "a@b.com"
    assert rotated.name == "Alice"


async def test_rotated_access_token_carries_correct_workspace_id() -> None:
    pair = await jwt_service.issue_token_pair("user-1", "acme-workspace", "a@b.com")

    rotated = await jwt_service.rotate_refresh_token(pair.refresh_token)
    claims = jwt_service.decode_access_token(rotated.access_token)

    assert claims.workspace_id == "acme-workspace"


async def test_revoked_refresh_token_can_no_longer_be_rotated() -> None:
    pair = await jwt_service.issue_token_pair("user-1", "default", "a@b.com")

    await jwt_service.revoke_refresh_token(pair.refresh_token)

    with pytest.raises(UnauthorizedError):
        await jwt_service.rotate_refresh_token(pair.refresh_token)


async def test_revoking_an_already_invalid_token_does_not_raise() -> None:
    """Blueprint 2.5: 'Refresh tokens invalidated on logout' - logout
    must be idempotent, never a 500 if called twice or with a token
    that was already rotated/expired."""

    await jwt_service.revoke_refresh_token("not-a-real-token-at-all")
    await jwt_service.revoke_refresh_token("fake-id.fake-secret")


async def test_malformed_refresh_token_is_rejected_without_raising_unhandled() -> None:
    with pytest.raises(UnauthorizedError):
        await jwt_service.rotate_refresh_token("no-dot-separator-here")


async def test_unknown_refresh_token_is_rejected() -> None:
    """A syntactically valid-looking token that was never actually
    issued (never stored in Redis) must be rejected, not silently
    accepted as belonging to nobody."""

    unknown_token = "00000000-0000-0000-0000-000000000000.fakesecret"
    with pytest.raises(UnauthorizedError):
        await jwt_service.rotate_refresh_token(unknown_token)
