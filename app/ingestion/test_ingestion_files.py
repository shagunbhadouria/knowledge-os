"""HTTP-level tests for POST /ingest/files and GET /ingest/status/{id}:
upload validation and error codes, chunking, re-upload dedup, status
aggregation, auth."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest

from app.ingestion.testing_support import (
    FakeRawEventsCollection,
    auth_headers,
    github_signature,
    make_docx,
    make_pdf,
)
from app.shared.constants import (
    BYTES_PER_MB,
    INGESTION_STREAM_NAME,
    MAX_UPLOAD_FILE_SIZE_MB,
)
from app.shared.limiter import limiter
from app.testing_support import api_client


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> None:
    limiter.reset()


FILES_URL = "/api/v1/ingest/files"
GITHUB_URL = "/api/v1/ingest/github/webhook"


def _push_body(*shas: str) -> bytes:
    commits = [{"id": sha, "message": f"commit {sha}"} for sha in shas]
    payload = {"repository": {"full_name": "acme/p"}, "ref": "main", "commits": commits}
    return json.dumps(payload).encode()


async def _post_github(client: Any, body: bytes) -> Any:
    return await client.post(
        GITHUB_URL,
        content=body,
        headers={
            "X-Hub-Signature-256": github_signature(body),
            "X-GitHub-Event": "push",
            "Content-Type": "application/json",
        },
    )


async def _stream_len() -> int:
    from app.database import redis as redis_module

    return int(await redis_module.get_client().xlen(INGESTION_STREAM_NAME))


async def _upload(
    client: Any, name: str, content: bytes, headers: dict[str, str]
) -> Any:
    return await client.post(
        FILES_URL,
        files={"file": (name, content, "application/octet-stream")},
        headers=headers,
    )


async def test_pdf_upload_is_chunked_stored_and_queued(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    pdf = make_pdf("Dynamic programming caches overlapping subproblems.")
    async with api_client() as client:
        response = await _upload(client, "dp.pdf", pdf, await auth_headers())

    assert response.status_code == 202
    data = response.json()["data"]
    assert data["status"] == "queued"
    assert data["file_id"] == hashlib.sha256(pdf).hexdigest()
    (doc,) = _raw_events.docs
    assert doc["external_id"] == f"file:{data['file_id']}:0"
    assert doc["normalized_event"]["author"] == "divya@x.com"
    assert "Dynamic programming" in doc["normalized_event"]["content"]
    assert await _stream_len() == 1


async def test_docx_upload_with_many_sentences_produces_multiple_chunks(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    paragraphs = [f"Operating systems schedule process number {i}." for i in range(400)]
    async with api_client() as client:
        response = await _upload(
            client, "os.docx", make_docx(paragraphs), await auth_headers()
        )
    assert response.status_code == 202
    assert len(_raw_events.docs) > 1
    assert await _stream_len() == len(_raw_events.docs)


async def test_reuploading_the_same_file_does_not_duplicate_chunks(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    pdf = make_pdf("Same bytes twice.")
    headers = await auth_headers()
    async with api_client() as client:
        first = await _upload(client, "a.pdf", pdf, headers)
        second = await _upload(client, "renamed.pdf", pdf, headers)
    assert first.json()["data"]["file_id"] == second.json()["data"]["file_id"]
    assert len(_raw_events.docs) == 1 and await _stream_len() == 1


async def test_upload_error_cases_use_locked_error_codes(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    headers = await auth_headers()
    oversize = b"%PDF-" + b"0" * (MAX_UPLOAD_FILE_SIZE_MB * BYTES_PER_MB)
    async with api_client() as client:
        txt = await _upload(client, "notes.txt", b"hello", headers)
        fake = await _upload(client, "evil.pdf", b"MZ not a pdf", headers)
        big = await _upload(client, "big.pdf", oversize, headers)
        blank = await _upload(client, "blank.pdf", make_pdf(""), headers)
    assert (txt.status_code, txt.json()["error"]["code"]) == (400, "UNSUPPORTED_FORMAT")
    assert (fake.status_code, fake.json()["error"]["code"]) == (
        400,
        "UNSUPPORTED_FORMAT",
    )
    assert (big.status_code, big.json()["error"]["code"]) == (413, "FILE_TOO_LARGE")
    assert (blank.status_code, blank.json()["error"]["code"]) == (
        400,
        "VALIDATION_ERROR",
    )
    assert _raw_events.docs == [] and await _stream_len() == 0


async def test_upload_requires_auth_and_a_file_part(_fake_redis: None) -> None:
    async with api_client() as client:
        no_auth = await client.post(FILES_URL, files={"file": ("a.pdf", make_pdf("x"))})
        no_file = await client.post(FILES_URL, headers=await auth_headers())
    assert no_auth.status_code == 401
    assert no_file.status_code in (400, 422)


# ---------------------------------------------------------------- Status


async def test_status_by_event_id_reflects_processing_state(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    async with api_client() as client:
        accepted = await _post_github(client, _push_body("a1"))
        event_id = accepted.json()["data"]["event_id"]
        headers = await auth_headers()

        pending = await client.get(f"/api/v1/ingest/status/{event_id}", headers=headers)
        _raw_events.docs[0].update(
            processing_status="failed", error_message="queue_unavailable"
        )
        failed = await client.get(f"/api/v1/ingest/status/{event_id}", headers=headers)

    assert pending.status_code == 200
    assert pending.json()["data"] == {
        "status": "pending",
        "neo4j_nodes_created": 0,
        "error_message": None,
    }
    assert failed.json()["data"]["status"] == "failed"
    assert failed.json()["data"]["error_message"] == "queue_unavailable"


async def test_status_reports_the_nodes_stored_on_the_event(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    """The status endpoint counts raw_events.neo4j_node_ids. It always
    read 0 because the pipeline never stored the ids."""

    async with api_client() as client:
        accepted = await _post_github(client, _push_body("a2"))
        event_id = accepted.json()["data"]["event_id"]
        _raw_events.docs[0].update(
            processing_status="processed",
            neo4j_node_ids=["source:a2", "concept:app/shared", "entity:Priya Sharma"],
        )
        response = await client.get(
            f"/api/v1/ingest/status/{event_id}", headers=await auth_headers()
        )

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "processed"
    assert response.json()["data"]["neo4j_nodes_created"] == 3


async def test_status_by_file_id_aggregates_all_chunks(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    paragraphs = [f"Memory management concept number {i}." for i in range(400)]
    headers = await auth_headers()
    async with api_client() as client:
        upload = await _upload(client, "m.docx", make_docx(paragraphs), headers)
        file_id = upload.json()["data"]["file_id"]
        assert len(_raw_events.docs) > 1

        pending = await client.get(f"/api/v1/ingest/status/{file_id}", headers=headers)
        for doc in _raw_events.docs:
            doc["processing_status"] = "excluded_private"
        private = await client.get(f"/api/v1/ingest/status/{file_id}", headers=headers)
        _raw_events.docs[0]["processing_status"] = "failed"
        failed = await client.get(f"/api/v1/ingest/status/{file_id}", headers=headers)

    assert pending.json()["data"]["status"] == "pending"
    assert private.json()["data"]["status"] == "excluded_private"
    assert failed.json()["data"]["status"] == "failed"


async def test_status_unknown_ids_are_404_not_500(
    _fake_redis: None, _raw_events: FakeRawEventsCollection
) -> None:
    headers = await auth_headers()
    async with api_client() as client:
        for event_id in ("5f1d7f3a8b1c2d3e4f5a6b7c", "not-an-id", "a" * 64):
            response = await client.get(
                f"/api/v1/ingest/status/{event_id}", headers=headers
            )
            assert response.status_code == 404, event_id
            assert response.json()["error"]["code"] == "NOT_FOUND"


async def test_status_requires_auth(_fake_redis: None) -> None:
    async with api_client() as client:
        response = await client.get("/api/v1/ingest/status/abc")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHORIZED"
