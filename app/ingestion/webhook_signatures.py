"""Webhook signature verification primitives.

Phase 4 scope only (Blueprint 4.2): the HMAC-SHA256 / signing-secret
*verification functions* required as security-layer deliverables, with
their own Phase 4 exit criteria ("Invalid GitHub webhook signature
returns 401 INVALID_SIGNATURE immediately"). The actual webhook
*routes* that call these - event extraction, Redis Streams
publishing, normalisation - are Blueprint 3.1/4.2 Phase 5 deliverables
and deliberately NOT built here; app/ingestion/routes.py stays on its
Phase 2 501 stubs until Phase 5. Building the routes now would mean
writing ingestion-pipeline code before the Redis Streams/normaliser
work that is supposed to receive it exists (Rule R-70: dependency
order matters).

Verified against each provider's own current documentation this
session (Rule R-61/R-62), not written from training-data memory:
- GitHub: https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries
- Slack: https://docs.slack.dev/authentication/verifying-requests-from-slack/
"""

from __future__ import annotations

import hashlib
import hmac
import time

from app.config import get_settings

_GITHUB_SIGNATURE_PREFIX = "sha256="
_SLACK_SIGNATURE_PREFIX = "v0="
_SLACK_SIGNATURE_VERSION = "v0"
# Slack's own docs: reject requests where the timestamp differs from
# local time by more than 5 minutes, to block replay attacks. Not an
# explicit Blueprint 2.4 line item, but part of Slack's documented
# verification requirement - omitting it would let a captured, validly
# -signed old request be replayed indefinitely.
_SLACK_MAX_TIMESTAMP_SKEW_SECONDS = 300


def verify_github_signature(payload_body: bytes, signature_header: str | None) -> bool:
    """Verify GitHub's X-Hub-Signature-256 header against the raw
    request body.

    GitHub computes an HMAC-SHA256 hex digest of the raw body using
    the configured webhook secret as the HMAC key, prefixed with
    "sha256=". Constant-time comparison (hmac.compare_digest) per
    GitHub's own documented examples - a naive == comparison leaks
    timing information about how many leading bytes matched, letting
    an attacker recover the correct signature byte-by-byte.

    payload_body must be the raw, unparsed request body bytes - not a
    re-serialized JSON object, which would not byte-for-byte match
    what GitHub actually signed.
    """

    if not signature_header or not signature_header.startswith(
        _GITHUB_SIGNATURE_PREFIX
    ):
        return False

    settings = get_settings()
    expected_hex = hmac.new(
        settings.github_webhook_secret.encode("utf-8"),
        payload_body,
        hashlib.sha256,
    ).hexdigest()
    expected_header = f"{_GITHUB_SIGNATURE_PREFIX}{expected_hex}"

    return hmac.compare_digest(expected_header, signature_header)


def verify_slack_signature(
    payload_body: bytes,
    signature_header: str | None,
    timestamp_header: str | None,
    *,
    now: float | None = None,
) -> bool:
    """Verify Slack's X-Slack-Signature header per Slack's documented
    request-signing scheme.

    Base string: "v0:" + timestamp + ":" + raw_body. HMAC-SHA256 hex
    digest of that base string using the signing secret, prefixed with
    "v0=". Also enforces Slack's documented timestamp freshness check
    (reject if the timestamp is more than 5 minutes from now) to
    prevent replay of a captured, validly-signed old request.

    now is injectable for testing; defaults to the real wall clock.
    """

    if not signature_header or not signature_header.startswith(_SLACK_SIGNATURE_PREFIX):
        return False
    if not timestamp_header:
        return False

    try:
        timestamp = int(timestamp_header)
    except ValueError:
        return False

    current_time = time.time() if now is None else now
    if abs(current_time - timestamp) > _SLACK_MAX_TIMESTAMP_SKEW_SECONDS:
        return False

    settings = get_settings()
    try:
        body_text = payload_body.decode("utf-8")
    except UnicodeDecodeError:
        return False
    base_string = f"{_SLACK_SIGNATURE_VERSION}:{timestamp_header}:{body_text}"
    expected_hex = hmac.new(
        settings.slack_signing_secret.encode("utf-8"),
        base_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    expected_header = f"{_SLACK_SIGNATURE_PREFIX}{expected_hex}"

    return hmac.compare_digest(expected_header, signature_header)
