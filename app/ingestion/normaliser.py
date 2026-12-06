"""Source-specific normalisers -> UnifiedEvent (Blueprint 3.1).

Pure functions: no I/O, no clock reads (callers pass `received_at`),
no side effects (R-39). One function per source type. Unsupported or
uninteresting events return an empty result - the route decides how to
respond, the normaliser never raises on 'not for us'.

external_id formats are the deduplication contract and must stay
stable across webhook redeliveries:
  github:commit:{repo}:{sha}                 one per commit in a push
  github:pr:{repo}:{n}:{action}:{updated_at}
  github:issue:{repo}:{n}:{action}:{updated_at}
  github:review_comment:{repo}:{comment_id}
  slack:message:{channel}:{ts}
  slack:reaction:{channel}:{ts}:{user}:{reaction}
  file:{sha256}:{chunk_index}
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.ingestion.chunker import chunk_text
from app.shared.event_schema import SourceType, UnifiedEvent

_MAX_FILES_LISTED = 20
# Slack message subtypes that are real human messages. Everything else
# (joins, bot posts, edits, deletes, file shares) is noise for a
# knowledge graph.
_SLACK_ALLOWED_SUBTYPES = {None, "thread_broadcast"}


def parse_timestamp(value: Any, fallback: datetime) -> datetime:
    """Parse an ISO-8601 string (GitHub) into an aware datetime; return
    `fallback` when missing or malformed."""

    if not isinstance(value, str) or not value:
        return fallback
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return fallback
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _join(*parts: str | None) -> str:
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def _repo(payload: dict[str, Any]) -> str:
    return str(payload.get("repository", {}).get("full_name", "unknown/unknown"))


def _login(user: Any) -> str | None:
    return user.get("login") if isinstance(user, dict) else None


def _commit_summary(commit: dict[str, Any]) -> str:
    """Diff summary line: counts plus the first few touched paths."""

    added = commit.get("added") or []
    modified = commit.get("modified") or []
    removed = commit.get("removed") or []
    touched = (added + modified + removed)[:_MAX_FILES_LISTED]
    if not touched:
        return ""
    counts = f"{len(added)} added, {len(modified)} modified, {len(removed)} removed"
    return f"Files changed ({counts}): {', '.join(touched)}"


def _github_push(payload: dict[str, Any], now: datetime) -> list[UnifiedEvent]:
    repo = _repo(payload)
    events: list[UnifiedEvent] = []
    for commit in payload.get("commits") or []:
        sha = commit.get("id")
        if not sha:
            continue
        author = commit.get("author") or {}
        events.append(
            UnifiedEvent(
                source_type=SourceType.GITHUB,
                external_id=f"github:commit:{repo}:{sha}",
                event_type="push_commit",
                content=_join(commit.get("message"), _commit_summary(commit)),
                author=author.get("username") or author.get("name"),
                occurred_at=parse_timestamp(commit.get("timestamp"), now),
                url=commit.get("url"),
                metadata={"repo": repo, "sha": sha, "ref": payload.get("ref")},
            )
        )
    return events


def _github_pr(payload: dict[str, Any], now: datetime) -> list[UnifiedEvent]:
    pr = payload.get("pull_request") or {}
    number, action = pr.get("number", payload.get("number")), payload.get("action")
    if number is None:
        return []
    repo, updated = _repo(payload), pr.get("updated_at") or ""
    return [
        UnifiedEvent(
            source_type=SourceType.GITHUB,
            external_id=f"github:pr:{repo}:{number}:{action}:{updated}",
            event_type=f"pull_request_{action}",
            content=_join(pr.get("title"), pr.get("body")),
            author=_login(pr.get("user")),
            occurred_at=parse_timestamp(updated, now),
            url=pr.get("html_url"),
            metadata={"repo": repo, "number": number, "merged": pr.get("merged")},
        )
    ]


def _github_issue(payload: dict[str, Any], now: datetime) -> list[UnifiedEvent]:
    issue = payload.get("issue") or {}
    number, action = issue.get("number"), payload.get("action")
    if number is None:
        return []
    repo, updated = _repo(payload), issue.get("updated_at") or ""
    return [
        UnifiedEvent(
            source_type=SourceType.GITHUB,
            external_id=f"github:issue:{repo}:{number}:{action}:{updated}",
            event_type=f"issue_{action}",
            content=_join(issue.get("title"), issue.get("body")),
            author=_login(issue.get("user")),
            occurred_at=parse_timestamp(updated, now),
            url=issue.get("html_url"),
            metadata={"repo": repo, "number": number},
        )
    ]


def _github_review_comment(
    payload: dict[str, Any], now: datetime
) -> list[UnifiedEvent]:
    comment, pr = payload.get("comment") or {}, payload.get("pull_request") or {}
    comment_id = comment.get("id")
    if comment_id is None:
        return []
    repo, number = _repo(payload), pr.get("number")
    return [
        UnifiedEvent(
            source_type=SourceType.GITHUB,
            external_id=f"github:review_comment:{repo}:{comment_id}",
            event_type="pull_request_review_comment",
            content=_join(comment.get("body")),
            author=_login(comment.get("user")),
            occurred_at=parse_timestamp(comment.get("created_at"), now),
            url=comment.get("html_url"),
            metadata={"repo": repo, "pr_number": number, "path": comment.get("path")},
        )
    ]


_GITHUB_HANDLERS: dict[
    str, Callable[[dict[str, Any], datetime], list[UnifiedEvent]]
] = {
    "push": _github_push,
    "pull_request": _github_pr,
    "issues": _github_issue,
    "pull_request_review_comment": _github_review_comment,
}


def normalise_github_event(
    event_type: str, payload: dict[str, Any], *, received_at: datetime
) -> list[UnifiedEvent]:
    """Normalise one GitHub webhook delivery (X-GitHub-Event value +
    parsed body). A push fans out to one event per commit. Unsupported
    event types and events with no text return []."""

    handler = _GITHUB_HANDLERS.get(event_type)
    if handler is None:
        return []
    return [e for e in handler(payload, received_at) if e.content.strip()]


def _slack_ts(ts: str, fallback: datetime) -> datetime:
    try:
        return datetime.fromtimestamp(float(ts), tz=UTC)
    except (ValueError, OverflowError, OSError):
        return fallback


def _slack_message(event: dict[str, Any], now: datetime) -> UnifiedEvent | None:
    if event.get("bot_id") or event.get("subtype") not in _SLACK_ALLOWED_SUBTYPES:
        return None
    channel, ts, text = event.get("channel"), event.get("ts"), event.get("text")
    if not (channel and ts and isinstance(text, str) and text.strip()):
        return None
    thread_ts = event.get("thread_ts")
    parent = (
        f"slack:message:{channel}:{thread_ts}"
        if thread_ts and thread_ts != ts
        else None
    )
    return UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id=f"slack:message:{channel}:{ts}",
        event_type="message",
        content=text.strip(),
        author=event.get("user"),
        occurred_at=_slack_ts(ts, now),
        parent_external_id=parent,
        metadata={"channel": channel, "ts": ts, "thread_ts": thread_ts},
    )


def _slack_reaction(event: dict[str, Any], now: datetime) -> UnifiedEvent | None:
    item, user, reaction = (
        event.get("item") or {},
        event.get("user"),
        event.get("reaction"),
    )
    channel, ts = item.get("channel"), item.get("ts")
    if not (channel and ts and user and reaction):
        return None
    return UnifiedEvent(
        source_type=SourceType.SLACK,
        external_id=f"slack:reaction:{channel}:{ts}:{user}:{reaction}",
        event_type="reaction_added",
        content=f":{reaction}:",
        author=user,
        occurred_at=_slack_ts(str(event.get("event_ts", "")), now),
        parent_external_id=f"slack:message:{channel}:{ts}",
        metadata={"channel": channel, "ts": ts, "reaction": reaction},
    )


def normalise_slack_event(
    payload: dict[str, Any], *, received_at: datetime
) -> UnifiedEvent | None:
    """Normalise a Slack Events API `event_callback` body. Returns None
    for event types we do not ingest, bot/system messages and empty
    text."""

    event = payload.get("event") or {}
    kind = event.get("type")
    if kind == "message":
        return _slack_message(event, received_at)
    if kind == "reaction_added":
        return _slack_reaction(event, received_at)
    return None


def normalise_file(
    *,
    filename: str,
    text: str,
    digest: str,
    uploader: str,
    received_at: datetime,
) -> list[UnifiedEvent]:
    """Chunk extracted file text into one UnifiedEvent per chunk
    (Blueprint 8.2: each chunk becomes a Source node + embedding)."""

    chunks = chunk_text(text)
    return [
        UnifiedEvent(
            source_type=SourceType.FILE,
            external_id=f"file:{digest}:{index}",
            event_type="file_chunk",
            content=chunk,
            author=uploader,
            occurred_at=received_at,
            metadata={
                "filename": filename,
                "file_hash": digest,
                "chunk_index": index,
                "chunk_count": len(chunks),
            },
        )
        for index, chunk in enumerate(chunks)
    ]
