"""Tests for app/ingestion/normaliser.py - payload shapes follow the
documented GitHub webhook and Slack Events API formats."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.ingestion.normaliser import (
    normalise_file,
    normalise_github_event,
    normalise_slack_event,
    parse_timestamp,
)
from app.shared.event_schema import SourceType

NOW = datetime(2026, 1, 1, tzinfo=UTC)
REPO = {"full_name": "acme/payments"}


def _push(commits: list[dict[str, Any]]) -> dict[str, Any]:
    return {"ref": "refs/heads/main", "repository": REPO, "commits": commits}


def test_push_fans_out_one_event_per_commit() -> None:
    payload = _push(
        [
            {
                "id": "a1",
                "message": "Move auth to JWT",
                "timestamp": "2026-03-04T10:00:00+05:30",
                "author": {"name": "Priya", "username": "ps2024"},
                "added": ["auth.py"],
                "modified": ["app.py"],
                "removed": [],
                "url": "https://github.com/acme/payments/commit/a1",
            },
            {"id": "b2", "message": "Fix typo", "author": {"name": "Arjun"}},
        ]
    )
    events = normalise_github_event("push", payload, received_at=NOW)
    assert [e.external_id for e in events] == [
        "github:commit:acme/payments:a1",
        "github:commit:acme/payments:b2",
    ]
    first = events[0]
    assert first.source_type is SourceType.GITHUB
    assert first.author == "ps2024"  # username preferred over display name
    assert "Move auth to JWT" in first.content
    assert "Files changed (1 added, 1 modified, 0 removed)" in first.content
    assert first.occurred_at.utcoffset() is not None
    assert events[1].author == "Arjun"
    assert events[1].occurred_at == NOW  # missing timestamp -> received_at


def test_push_commit_external_id_is_stable_across_redelivery() -> None:
    payload = _push([{"id": "a1", "message": "x"}])
    first = normalise_github_event("push", payload, received_at=NOW)
    again = normalise_github_event(
        "push", payload, received_at=datetime(2030, 1, 1, tzinfo=UTC)
    )
    assert first[0].external_id == again[0].external_id


def test_push_with_no_commits_or_blank_message_yields_nothing() -> None:
    assert normalise_github_event("push", _push([]), received_at=NOW) == []
    blank = _push([{"id": "z", "message": "   "}])
    assert normalise_github_event("push", blank, received_at=NOW) == []


def test_pull_request_event() -> None:
    payload = {
        "action": "opened",
        "number": 147,
        "repository": REPO,
        "pull_request": {
            "number": 147,
            "title": "Switch to MongoDB",
            "body": "Schema flexibility for event types.",
            "user": {"login": "ps2024"},
            "html_url": "https://github.com/acme/payments/pull/147",
            "updated_at": "2026-03-04T10:00:00Z",
            "merged": False,
        },
    }
    (event,) = normalise_github_event("pull_request", payload, received_at=NOW)
    assert event.external_id == (
        "github:pr:acme/payments:147:opened:2026-03-04T10:00:00Z"
    )
    assert event.content == "Switch to MongoDB\n\nSchema flexibility for event types."
    assert event.event_type == "pull_request_opened"
    assert event.author == "ps2024"


def test_pull_request_without_number_is_skipped() -> None:
    payload = {"action": "opened", "repository": REPO, "pull_request": {"title": "x"}}
    assert normalise_github_event("pull_request", payload, received_at=NOW) == []


def test_issue_event_and_missing_body() -> None:
    payload = {
        "action": "opened",
        "repository": REPO,
        "issue": {
            "number": 9,
            "title": "Login fails",
            "body": None,
            "user": {"login": "arjun"},
            "updated_at": "2026-02-01T00:00:00Z",
        },
    }
    (event,) = normalise_github_event("issues", payload, received_at=NOW)
    assert event.content == "Login fails"
    assert event.external_id.startswith("github:issue:acme/payments:9:opened:")


def test_pull_request_review_comment_event() -> None:
    payload = {
        "action": "created",
        "repository": REPO,
        "pull_request": {"number": 147},
        "comment": {
            "id": 555,
            "body": "Why not keep Postgres here?",
            "user": {"login": "priya"},
            "path": "db.py",
            "created_at": "2026-03-05T09:00:00Z",
        },
    }
    (event,) = normalise_github_event(
        "pull_request_review_comment", payload, received_at=NOW
    )
    assert event.external_id == "github:review_comment:acme/payments:555"
    assert event.metadata["pr_number"] == 147
    assert event.content == "Why not keep Postgres here?"


def test_unsupported_github_event_types_return_empty() -> None:
    for kind in ("ping", "star", "fork", "workflow_run", ""):
        assert normalise_github_event(kind, {"zen": "x"}, received_at=NOW) == []


def _slack(event: dict[str, Any]) -> dict[str, Any]:
    return {"type": "event_callback", "event_id": "Ev1", "event": event}


def test_slack_message() -> None:
    event = normalise_slack_event(
        _slack(
            {
                "type": "message",
                "user": "U1",
                "text": " we decided to use JWT ",
                "ts": "1700000000.000100",
                "channel": "C1",
            }
        ),
        received_at=NOW,
    )
    assert event is not None
    assert event.external_id == "slack:message:C1:1700000000.000100"
    assert event.content == "we decided to use JWT"
    assert event.parent_external_id is None
    assert event.occurred_at == datetime.fromtimestamp(1700000000.0001, tz=UTC)


def test_slack_thread_reply_points_at_parent_but_parent_itself_does_not() -> None:
    reply = normalise_slack_event(
        _slack(
            {
                "type": "message",
                "user": "U2",
                "text": "agreed",
                "ts": "200.2",
                "thread_ts": "100.1",
                "channel": "C1",
            }
        ),
        received_at=NOW,
    )
    parent = normalise_slack_event(
        _slack(
            {
                "type": "message",
                "user": "U1",
                "text": "proposal",
                "ts": "100.1",
                "thread_ts": "100.1",
                "channel": "C1",
            }
        ),
        received_at=NOW,
    )
    assert reply is not None and parent is not None
    assert reply.parent_external_id == "slack:message:C1:100.1"
    assert parent.parent_external_id is None


def test_slack_noise_is_ignored() -> None:
    base: dict[str, Any] = {
        "type": "message",
        "ts": "1.1",
        "channel": "C1",
        "text": "hi",
        "user": "U",
    }
    ignored: list[dict[str, Any]] = [
        {**base, "bot_id": "B1"},
        {**base, "subtype": "channel_join"},
        {**base, "subtype": "message_changed"},
        {**base, "text": "   "},
        {**base, "channel": None},
        {"type": "channel_created"},
    ]
    for event in ignored:
        assert normalise_slack_event(_slack(event), received_at=NOW) is None


def test_slack_reaction_event() -> None:
    event = normalise_slack_event(
        _slack(
            {
                "type": "reaction_added",
                "user": "U3",
                "reaction": "white_check_mark",
                "item": {"type": "message", "channel": "C1", "ts": "100.1"},
                "event_ts": "300.3",
            }
        ),
        received_at=NOW,
    )
    assert event is not None
    assert event.external_id == "slack:reaction:C1:100.1:U3:white_check_mark"
    assert event.parent_external_id == "slack:message:C1:100.1"
    assert event.content == ":white_check_mark:"


def test_slack_garbage_timestamp_falls_back_to_received_at() -> None:
    event = normalise_slack_event(
        _slack({"type": "message", "text": "x", "ts": "not-a-number", "channel": "C"}),
        received_at=NOW,
    )
    assert event is not None and event.occurred_at == NOW


def test_file_chunks_get_indexed_stable_ids_and_metadata() -> None:
    text = " ".join(f"Sentence number {i} about operating systems." for i in range(300))
    events = normalise_file(
        filename="os.pdf",
        text=text,
        digest="ab" * 32,
        uploader="d@x.com",
        received_at=NOW,
    )
    assert len(events) > 1
    assert events[0].external_id == f"file:{'ab' * 32}:0"
    assert events[1].external_id == f"file:{'ab' * 32}:1"
    assert {e.metadata["chunk_count"] for e in events} == {len(events)}
    assert all(e.source_type is SourceType.FILE for e in events)
    assert all(e.author == "d@x.com" for e in events)


def test_parse_timestamp_handles_z_naive_and_garbage() -> None:
    assert parse_timestamp("2026-01-02T03:04:05Z", NOW).tzinfo is not None
    assert parse_timestamp("2026-01-02T03:04:05", NOW).tzinfo == UTC
    assert parse_timestamp("garbage", NOW) == NOW
    assert parse_timestamp(None, NOW) == NOW
