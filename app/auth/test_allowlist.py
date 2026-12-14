"""Tests for the Google sign-in email/domain allowlist."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.auth import service
from app.shared.errors import UnauthorizedError


def _settings(
    *, emails: str = "", domains: str = "", node_env: str = "development"
) -> SimpleNamespace:
    return SimpleNamespace(
        allowed_emails=emails,
        google_allowed_emails="",
        allowed_domains=domains,
        google_allowed_domains="",
        node_env=node_env,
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


def test_production_with_no_allowlist_refuses_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty allowlist in production means the app is open to the world."""

    monkeypatch.setattr(
        service, "get_settings", lambda: _settings(node_env="production")
    )

    with pytest.raises(UnauthorizedError) as exc:
        service._enforce_allowlist("anyone@anywhere.test")

    assert "ALLOWED_EMAILS" in exc.value.message


def test_production_with_an_email_allowlist_signs_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: _settings(emails="alice@example.com", node_env="production"),
    )

    service._enforce_allowlist("Alice@Example.com")
