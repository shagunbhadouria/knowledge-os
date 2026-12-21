"""Send correctly signed GitHub and Slack test events to a running app (Group D).

Each command repeats one manual backend scenario against a running OmniRAG API.
Secrets come from environment variables or the project `.env`.

Examples (run from the project root, app on http://localhost:3001):

    .venv/bin/python scripts/send_test_events.py contradiction
    .venv/bin/python scripts/send_test_events.py drift
    .venv/bin/python scripts/send_test_events.py privacy
    .venv/bin/python scripts/send_test_events.py duplicate
    .venv/bin/python scripts/send_test_events.py bad-signature
    .venv/bin/python scripts/send_test_events.py stale-slack
    .venv/bin/python scripts/send_test_events.py rate-limit

The Cypher checks read Neo4j from the host. If `.env` points at the Docker
service name `neo4j`, pass `--neo4j-uri bolt://localhost:7687`.
D6 (MongoDB failure during processing and the dead-letter stream) is covered
by `tests/test_group_d_integration.py` in CI; it needs a forced failure inside
the running app.

Token: pass `--token`, set OMNI_RAG_TOKEN, or let the script build a dev token
with scripts/dev_token.py from JWT_PRIVATE_KEY in `.env`.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

_SENSITIVE_TEXT = (
    "Priya Sharma performance review: termination letter, salary details "
    "and her medical diagnosis from the medical record."
)


def _env_file_values() -> dict[str, str]:
    path = _PROJECT_ROOT / ".env"
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def _env(name: str, default: str | None = None) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    return _env_file_values().get(name, default)


def _default_token() -> str:
    explicit = _env("OMNI_RAG_TOKEN")
    if explicit:
        return explicit
    try:
        from scripts import dev_token
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Cannot load scripts/dev_token.py; pass --token") from exc
    try:
        with contextlib.redirect_stdout(sys.stderr):
            key = dev_token.load_private_key()
            return str(dev_token.generate_token(key))
    except SystemExit as exc:
        raise RuntimeError("No dev token available; pass --token") from exc


def _request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, str], str]:
    request = urllib.request.Request(
        url, data=data, headers=headers or {}, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return (
                int(response.status),
                {key: value for key, value in response.headers.items()},
                response.read().decode("utf-8"),
            )
    except urllib.error.HTTPError as exc:
        return (
            int(exc.code),
            {key: value for key, value in exc.headers.items()},
            exc.read().decode("utf-8"),
        )


def _json_body(body: str) -> Any:
    try:
        return json.loads(body)
    except ValueError:
        return body


def _github_headers(
    body: bytes, *, delivery: str, secret: str | None = None
) -> dict[str, str]:
    key = (
        secret if secret is not None else _env("GITHUB_WEBHOOK_SECRET", "") or ""
    ).encode()
    signature = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": signature,
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": delivery,
        "Content-Type": "application/json",
    }


def _slack_headers(
    body: bytes, *, timestamp: int | None = None, secret: str | None = None
) -> dict[str, str]:
    stamp = str(int(time.time()) if timestamp is None else timestamp)
    key = (
        secret if secret is not None else _env("SLACK_SIGNING_SECRET", "") or ""
    ).encode()
    base = f"v0:{stamp}:".encode() + body
    signature = "v0=" + hmac.new(key, base, hashlib.sha256).hexdigest()
    return {
        "X-Slack-Signature": signature,
        "X-Slack-Request-Timestamp": stamp,
        "Content-Type": "application/json",
    }


def _slack_body(
    text: str, *, ts: str, channel: str, user: str = "Priya Sharma"
) -> bytes:
    return json.dumps(
        {
            "type": "event_callback",
            "event_id": f"Ev{ts}",
            "event": {
                "type": "message",
                "user": user,
                "text": text,
                "ts": ts,
                "channel": channel,
            },
        }
    ).encode()


def _github_body(sha: str, message: str) -> bytes:
    return json.dumps(
        {
            "ref": "refs/heads/main",
            "repository": {"full_name": "acme/payments"},
            "commits": [
                {"id": sha, "message": message, "author": {"username": "ps2024"}}
            ],
        }
    ).encode()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _post_slack(
    base_url: str, text: str, *, ts: str, channel: str, user: str = "Priya Sharma"
) -> dict[str, Any]:
    body = _slack_body(text, ts=ts, channel=channel, user=user)
    status, _headers, response = _request(
        "POST",
        f"{base_url}/api/v1/ingest/slack/webhook",
        headers=_slack_headers(body),
        data=body,
    )
    return {"status": status, "body": _json_body(response)}


def _post_github(base_url: str, body: bytes, *, delivery: str) -> dict[str, Any]:
    status, _headers, response = _request(
        "POST",
        f"{base_url}/api/v1/ingest/github/webhook",
        headers=_github_headers(body, delivery=delivery),
        data=body,
    )
    return {"status": status, "body": _json_body(response)}


def _event_id(response: dict[str, Any]) -> str:
    body = response.get("body")
    if isinstance(body, dict):
        data = body.get("data") or {}
        if isinstance(data, dict) and data.get("event_id"):
            return str(data["event_id"])
    raise RuntimeError(f"Webhook response has no event_id: {response}")


def _wait_status(
    base_url: str, token: str, event_id: str, *, timeout: float = 30.0
) -> dict[str, Any]:
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while time.time() < deadline:
        status, _headers, response = _request(
            "GET",
            f"{base_url}/api/v1/ingest/status/{event_id}",
            headers=_auth(token),
        )
        last = {"http_status": status, "body": _json_body(response)}
        body = last["body"]
        if isinstance(body, dict):
            state = (body.get("data") or {}).get("status")
            if state in {"processed", "excluded_private", "failed"}:
                return last
        time.sleep(0.2)
    raise RuntimeError(f"Event {event_id} was not processed in {timeout}s: {last}")


def _query(base_url: str, token: str, question: str) -> dict[str, Any]:
    body = json.dumps({"question": question}).encode()
    status, _headers, response = _request(
        "POST",
        f"{base_url}/api/v1/query",
        headers={**_auth(token), "Content-Type": "application/json"},
        data=body,
    )
    payload = _json_body(response)
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    return {
        "status": status,
        "answer": data.get("answer"),
        "confidence": data.get("confidence"),
    }


def _get_json(
    base_url: str, token: str, path: str, params: dict[str, str]
) -> dict[str, Any]:
    url = f"{base_url}{path}?{urllib.parse.urlencode(params)}"
    status, _headers, response = _request("GET", url, headers=_auth(token))
    return {"status": status, "body": _json_body(response)}


def _default_neo4j_uri() -> str:
    uri = _env("NEO4J_URI", "bolt://localhost:7687") or "bolt://localhost:7687"
    if "//neo4j:" in uri:
        return "bolt://localhost:7687"
    return uri


def _cypher(query: str, **params: Any) -> Any:
    try:
        from neo4j import GraphDatabase
    except ImportError as exc:
        return {"skipped": f"neo4j driver not installed: {exc}"}
    uri = _default_neo4j_uri()
    user = _env("NEO4J_USERNAME", "neo4j") or "neo4j"
    password = _env("NEO4J_PASSWORD", "") or ""
    try:
        driver = GraphDatabase.driver(uri, auth=(user, password))
        try:
            with driver.session() as session:
                return [record.data() for record in session.run(query, **params)]
        finally:
            driver.close()
    except Exception as exc:  # noqa: BLE001 - printed, never hidden
        return {"error": f"Cypher check failed against {uri}: {exc}"}


def _command_contradiction(args: argparse.Namespace) -> dict[str, Any]:
    token = args.token or _default_token()
    base = args.base_url.rstrip("/")
    ts_base = time.time()
    ts1, ts2 = f"{ts_base:.6f}", f"{ts_base + 1:.6f}"
    channel = args.channel
    first = _post_slack(base, "we use PostgreSQL for payments", ts=ts1, channel=channel)
    status1 = _wait_status(base, token, _event_id(first))
    before = _query(base, token, "Which database do we use for payments?")
    second = _post_slack(base, "we use MongoDB for payments", ts=ts2, channel=channel)
    status2 = _wait_status(base, token, _event_id(second))
    after = _query(base, token, "Which database do we use for payments?")
    cypher = _cypher(
        "MATCH (x:Contradiction)-[:CONTRADICTS]->(c:Concept) "
        "MATCH (c)-[:MENTIONED_IN]->(s:Source) "
        "RETURN x.type AS type, x.description AS description, "
        "collect(DISTINCT c.name) AS concepts, "
        "collect(DISTINCT s.external_id) AS sources"
    )
    return {
        "first_message": {"external_id": f"slack:message:{channel}:{ts1}", **status1},
        "second_message": {"external_id": f"slack:message:{channel}:{ts2}", **status2},
        "confidence_before": before,
        "confidence_after": after,
        "confidence_dropped": (after.get("confidence") or 0)
        < (before.get("confidence") or 0),
        "cypher_result": cypher,
    }


def _command_drift(args: argparse.Namespace) -> dict[str, Any]:
    token = args.token or _default_token()
    base = args.base_url.rstrip("/")
    old_ts = str(datetime(2026, 1, 1, 12, 0, tzinfo=UTC).timestamp())
    new_ts = str(datetime(2026, 6, 1, 12, 0, tzinfo=UTC).timestamp())
    first = _post_slack(
        base,
        "We decided to use MongoDB for analytics.",
        ts=old_ts,
        channel="C_DRIFT_TEST",
    )
    first_status = _wait_status(base, token, _event_id(first))
    second = _post_slack(
        base,
        "We decided we no longer use MongoDB for analytics.",
        ts=new_ts,
        channel="C_DRIFT_TEST",
    )
    second_status = _wait_status(base, token, _event_id(second))
    drifted = _get_json(
        base,
        token,
        "/api/v1/graph/drift/MongoDB",
        {"from": "2026-02-01T00:00:00Z", "to": "2026-07-01T00:00:00Z"},
    )
    same_state = _get_json(
        base,
        token,
        "/api/v1/graph/drift/MongoDB",
        {"from": "2026-01-02T00:00:00Z", "to": "2026-01-15T00:00:00Z"},
    )
    return {
        "old_state_event": first_status,
        "new_state_event": second_status,
        "drift": drifted,
        "same_state": same_state,
    }


def _command_privacy(args: argparse.Namespace) -> dict[str, Any]:
    token = args.token or _default_token()
    base = args.base_url.rstrip("/")
    ts = f"{time.time():.6f}"
    channel = "C_PRIVATE_TEST"
    response = _post_slack(
        base, _SENSITIVE_TEXT, ts=ts, channel=channel, user="Priya Sharma"
    )
    status = _wait_status(base, token, _event_id(response))
    external_id = f"slack:message:{channel}:{ts}"
    source_check = _cypher(
        "MATCH (s:Source {external_id: $external_id}) RETURN count(s) AS sources",
        external_id=external_id,
    )
    text_check = _cypher(
        "MATCH (n) UNWIND keys(n) AS k WITH n, k "
        "WHERE toString(n[k]) CONTAINS 'medical diagnosis' "
        "RETURN count(DISTINCT n) AS matches"
    )
    return {
        "webhook": response,
        "status": status,
        "source_check": source_check,
        "sensitive_text_check": text_check,
    }


def _command_duplicate(args: argparse.Namespace) -> dict[str, Any]:
    token = args.token or _default_token()
    base = args.base_url.rstrip("/")
    sha = f"dup-{int(time.time())}"
    body = _github_body(sha, "We decided to move the payments service to MongoDB.")
    external_id = f"github:commit:acme/payments:{sha}"
    first = _post_github(base, body, delivery=f"{sha}-1")
    status = _wait_status(base, token, _event_id(first))
    second = _post_github(base, body, delivery=f"{sha}-2")
    third = _post_github(base, body, delivery=f"{sha}-3")
    check = _cypher(
        "MATCH (s:Source {external_id: $external_id}) RETURN count(s) AS sources",
        external_id=external_id,
    )
    return {
        "first_delivery": first,
        "processing_status": status,
        "second_delivery": second,
        "third_delivery": third,
        "cypher_result": check,
    }


def _command_bad_signature(args: argparse.Namespace) -> dict[str, Any]:
    base = args.base_url.rstrip("/")
    body = _github_body("bad-sig", "We decided to use MongoDB.")
    headers = _github_headers(body, delivery="bad-sig", secret="wrong-secret")
    gh_status, _gh_headers, gh_body = _request(
        "POST",
        f"{base}/api/v1/ingest/github/webhook",
        headers=headers,
        data=body,
    )
    slack_body = _slack_body(
        "we use PostgreSQL for payments",
        ts=f"{time.time():.6f}",
        channel="C_BAD_SIG",
    )
    slack_status, _slack_headers_out, slack_response = _request(
        "POST",
        f"{base}/api/v1/ingest/slack/webhook",
        headers=_slack_headers(slack_body, secret="wrong-secret"),
        data=slack_body,
    )
    return {
        "github": {"status": gh_status, "body": _json_body(gh_body)},
        "slack": {"status": slack_status, "body": _json_body(slack_response)},
    }


def _command_stale_slack(args: argparse.Namespace) -> dict[str, Any]:
    base = args.base_url.rstrip("/")
    body = _slack_body(
        "we use PostgreSQL for payments",
        ts=f"{time.time():.6f}",
        channel="C_STALE",
    )
    stale = int(time.time()) - 301
    status, _headers, response = _request(
        "POST",
        f"{base}/api/v1/ingest/slack/webhook",
        headers=_slack_headers(body, timestamp=stale),
        data=body,
    )
    return {
        "signed_at": stale,
        "age_seconds": int(time.time()) - stale,
        "status": status,
        "body": _json_body(response),
    }


def _command_rate_limit(args: argparse.Namespace) -> dict[str, Any]:
    token = args.token or _default_token()
    base = args.base_url.rstrip("/")
    url = (
        f"{base}/api/v1/graph/drift/PostgreSQL?"
        "from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"
    )
    allowed = 0
    for _ in range(200):
        status, headers, response = _request("GET", url, headers=_auth(token))
        if status == 429:
            return {
                "allowed_before_limit": allowed,
                "status": status,
                "retry_after": headers.get("Retry-After"),
                "body": _json_body(response),
            }
        allowed += 1
    return {"error": "No 429 seen within 200 requests", "allowed": allowed}


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--base-url",
        default=_env("OMNI_RAG_BASE_URL", "http://localhost:3001")
        or "http://localhost:3001",
        help="Running API base URL (default http://localhost:3001).",
    )
    common.add_argument("--token", default=None, help="JWT bearer token.")
    parser = argparse.ArgumentParser(
        description="Send signed GitHub and Slack test events to a running app."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    contradiction = sub.add_parser(
        "contradiction", parents=[common], help="D1: conflicting Slack messages."
    )
    contradiction.add_argument("--channel", default="C_PAYMENTS_TEST")
    contradiction.set_defaults(func=_command_contradiction)
    sub.add_parser(
        "drift", parents=[common], help="D2: two MongoDB states and drift checks."
    ).set_defaults(func=_command_drift)
    sub.add_parser(
        "privacy", parents=[common], help="D3: sensitive HR/medical message."
    ).set_defaults(func=_command_privacy)
    sub.add_parser(
        "duplicate", parents=[common], help="D4: same GitHub push three times."
    ).set_defaults(func=_command_duplicate)
    sub.add_parser(
        "bad-signature", parents=[common], help="D5: bad GitHub and Slack signatures."
    ).set_defaults(func=_command_bad_signature)
    sub.add_parser(
        "stale-slack", parents=[common], help="D5: Slack timestamp older than 5 min."
    ).set_defaults(func=_command_stale_slack)
    sub.add_parser(
        "rate-limit", parents=[common], help="D5: send until 429 with Retry-After."
    ).set_defaults(func=_command_rate_limit)
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    result = args.func(args)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
