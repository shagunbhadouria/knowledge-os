"""Tests for the Google sign-in email/domain allowlist."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.auth import service
from app.shared.errors import UnauthorizedError


def _settings(*, emails: str = "", domains: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        allowed_emails=emails,
        google_allowed_emails="",
        allowed_domains=domains,
        google_allowed_domains="",
    )


def test_allowed_domain_signs_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        service, "get_settings", lambda: _settings(domains="example.com")
    )

    service._enforce_allowlist("alice@example.com")


def test_other_domain_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        service, "get_settings", lambda: _settings(domains="example.com")
    )

    with pytest.raises(UnauthorizedError) as exc:
        service._enforce_allowlist("bob@other.com")

    assert exc.value.message == "Email address is not allowed to sign in."


def test_empty_allowlist_allows_everyone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "get_settings", lambda: _settings())

    service._enforce_allowlist("anyone@anywhere.test")
