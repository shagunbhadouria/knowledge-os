"""Tests for the helpers behind GET /graph/node/{id}'s derived fields."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.graph.node_detail import is_verified, recency_days


def test_is_verified_is_false_for_a_plain_node() -> None:
    assert is_verified({"name": "PostgreSQL"}) is False


def test_is_verified_reads_the_trust_tier() -> None:
    assert is_verified({"trust_tier": "community_verified"}) is True
    assert is_verified({"trust_tier": "approved"}) is True
    assert is_verified({"trust_tier": "ai_draft"}) is False


def test_is_verified_reads_the_verified_flag() -> None:
    assert is_verified({"verified": True}) is True


def test_recency_days_is_none_without_a_source_date() -> None:
    assert recency_days(None, now=datetime.now(UTC)) is None


def test_recency_days_counts_whole_days() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)

    assert recency_days(now - timedelta(days=10, hours=3), now=now) == 10


def test_recency_days_treats_a_naive_timestamp_as_utc() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)

    assert recency_days(datetime(2026, 5, 30, 12, 0), now=now) == 1


def test_recency_days_is_zero_for_a_future_timestamp() -> None:
    now = datetime(2026, 6, 1, tzinfo=UTC)

    assert recency_days(now + timedelta(days=2), now=now) == 0
