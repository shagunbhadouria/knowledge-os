"""Tests for app/ingestion/webhook_signatures.py.

Includes Slack's own officially published test vector (from
https://docs.slack.dev/authentication/verifying-requests-from-slack/)
as a regression guard, not just internally-consistent round-trip
tests - a bug in the base-string construction or hash algorithm could
otherwise pass every test that only checks the module against itself.
That exact bug happened during development this session: an earlier
draft of this test used a URL-*decoded* copy of Slack's example body
(from a lossy search-result snippet) and failed against the real
vector, even though the signing/verification logic itself was
correct - the corrected, URL-*encoded* body below is copied from a
direct fetch of Slack's page, not a search snippet.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Generator

import pytest

from app.config import get_settings
from app.ingestion.webhook_signatures import (
    verify_github_signature,
    verify_slack_signature,
)

_SLACK_OFFICIAL_SECRET = "8f742231b10e8888abcd99yyyzzz85a5"
_SLACK_OFFICIAL_TIMESTAMP = "1531420618"
_SLACK_OFFICIAL_BODY = (
    b"token=xyzz0WbapA4vBCDEFasx0q6G&team_id=T1DC2JH3J&team_domain=testteamnow"
    b"&channel_id=G8PSS9T3V&channel_name=foobar&user_id=U2CERLKJA"
    b"&user_name=roadrunner&command=%2Fwebhook-collect&text="
    b"&response_url=https%3A%2F%2Fhooks.slack.com%2Fcommands%2FT1DC2JH3J"
    b"%2F397700885554%2F96rGlfmibIGlgcZRskXaIFfN"
    b"&trigger_id=398738663015.47445629121.803a0bc887a14d10d2c447fce8b6703c"
)
_SLACK_OFFICIAL_SIGNATURE = (
    "v0=a2114d57b48eac39b9ad189dd8316235a7b4a8d21a10bd27519666489c69b503"
)

_GITHUB_TEST_SECRET = "It is a Secret to Everybody"
_GITHUB_TEST_BODY = b"Hello, World!"


@pytest.fixture(autouse=True)
def _isolated_webhook_secrets() -> Generator[None, None, None]:
    """get_settings() is @lru_cache'd (app/config.py) - a process-wide
    singleton shared by every test in the suite, not just this file.
    Setting github_webhook_secret/slack_signing_secret to fixed test
    values here, without restoring them afterward, would leak into
    unrelated tests elsewhere in the suite that also call
    get_settings() - the same class of cross-test state leakage
    already caught once this session with slowapi's Limiter singleton
    in app/auth/test_auth.py. Snapshot the real values, install the
    test secrets, then restore on teardown."""

    settings = get_settings()
    original_github_secret = settings.github_webhook_secret
    original_slack_secret = settings.slack_signing_secret

    settings.github_webhook_secret = _GITHUB_TEST_SECRET
    settings.slack_signing_secret = _SLACK_OFFICIAL_SECRET

    yield

    settings.github_webhook_secret = original_github_secret
    settings.slack_signing_secret = original_slack_secret


async def test_slack_official_documented_test_vector_verifies() -> None:
    """Regression guard: this exact input/output pair is Slack's own
    published worked example, not internally generated - if this
    fails, the base-string format or hash algorithm is wrong, not the
    test."""

    result = verify_slack_signature(
        _SLACK_OFFICIAL_BODY,
        _SLACK_OFFICIAL_SIGNATURE,
        _SLACK_OFFICIAL_TIMESTAMP,
        now=int(_SLACK_OFFICIAL_TIMESTAMP),
    )

    assert result is True


async def test_slack_signature_rejects_tampered_signature() -> None:
    last_char = _SLACK_OFFICIAL_SIGNATURE[-1]
    tampered = _SLACK_OFFICIAL_SIGNATURE[:-1] + ("0" if last_char != "0" else "1")

    result = verify_slack_signature(
        _SLACK_OFFICIAL_BODY,
        tampered,
        _SLACK_OFFICIAL_TIMESTAMP,
        now=int(_SLACK_OFFICIAL_TIMESTAMP),
    )

    assert result is False


async def test_slack_signature_rejects_tampered_body() -> None:
    result = verify_slack_signature(
        _SLACK_OFFICIAL_BODY + b"&extra=field",
        _SLACK_OFFICIAL_SIGNATURE,
        _SLACK_OFFICIAL_TIMESTAMP,
        now=int(_SLACK_OFFICIAL_TIMESTAMP),
    )

    assert result is False


async def test_slack_signature_rejects_stale_timestamp_replay_protection() -> None:
    """Slack's own docs: reject requests more than 5 minutes old."""

    stale_now = int(_SLACK_OFFICIAL_TIMESTAMP) + 301

    result = verify_slack_signature(
        _SLACK_OFFICIAL_BODY,
        _SLACK_OFFICIAL_SIGNATURE,
        _SLACK_OFFICIAL_TIMESTAMP,
        now=stale_now,
    )

    assert result is False


async def test_slack_signature_accepts_timestamp_within_skew_window() -> None:
    within_window_now = int(_SLACK_OFFICIAL_TIMESTAMP) + 299

    result = verify_slack_signature(
        _SLACK_OFFICIAL_BODY,
        _SLACK_OFFICIAL_SIGNATURE,
        _SLACK_OFFICIAL_TIMESTAMP,
        now=within_window_now,
    )

    assert result is True


async def test_slack_signature_rejects_missing_signature_header() -> None:
    assert (
        verify_slack_signature(_SLACK_OFFICIAL_BODY, None, _SLACK_OFFICIAL_TIMESTAMP)
        is False
    )


async def test_slack_signature_rejects_missing_timestamp_header() -> None:
    assert (
        verify_slack_signature(_SLACK_OFFICIAL_BODY, _SLACK_OFFICIAL_SIGNATURE, None)
        is False
    )


async def test_slack_signature_rejects_malformed_timestamp() -> None:
    assert (
        verify_slack_signature(
            _SLACK_OFFICIAL_BODY, _SLACK_OFFICIAL_SIGNATURE, "not-a-number"
        )
        is False
    )


async def test_slack_signature_rejects_header_missing_v0_prefix() -> None:
    bare_hex = _SLACK_OFFICIAL_SIGNATURE.removeprefix("v0=")

    assert (
        verify_slack_signature(
            _SLACK_OFFICIAL_BODY, bare_hex, _SLACK_OFFICIAL_TIMESTAMP
        )
        is False
    )


def _github_signature_for(body: bytes, secret: str = _GITHUB_TEST_SECRET) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


async def test_github_signature_verifies_correct_hmac() -> None:
    signature = _github_signature_for(_GITHUB_TEST_BODY)

    assert verify_github_signature(_GITHUB_TEST_BODY, signature) is True


async def test_github_signature_rejects_tampered_body() -> None:
    signature = _github_signature_for(_GITHUB_TEST_BODY)

    assert verify_github_signature(_GITHUB_TEST_BODY + b"!", signature) is False


async def test_github_signature_rejects_wrong_secret() -> None:
    signature = _github_signature_for(_GITHUB_TEST_BODY, secret="wrong-secret")

    assert verify_github_signature(_GITHUB_TEST_BODY, signature) is False


async def test_github_signature_rejects_missing_header() -> None:
    assert verify_github_signature(_GITHUB_TEST_BODY, None) is False


async def test_github_signature_rejects_header_missing_sha256_prefix() -> None:
    """A signature header without the sha256= prefix must be rejected
    outright, not stripped-and-compared - accepting an unprefixed
    value would also silently accept the legacy, weaker X-Hub-Signature
    (SHA-1) format under the wrong header name."""

    assert verify_github_signature(_GITHUB_TEST_BODY, "deadbeefcafe") is False
