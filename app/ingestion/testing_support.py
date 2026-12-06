"""In-memory stand-in for the raw_events Motor collection, for unit
tests only. Implements just the calls app/database/mongo_repository.py
makes, including the UNIQUE index on external_id (raises the same
DuplicateKeyError a real index would), so the real repository code runs
unchanged under test. Real-MongoDB proof lives in
tests/test_phase5_integration.py.

Named testing_support.py, not test_*.py, so pytest does not collect it
(same convention as app/testing_support.py).
"""

from __future__ import annotations

import hashlib
import hmac
import io
import re
import time
from collections.abc import AsyncIterator
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

from bson import ObjectId
from docx import Document
from pymongo.errors import DuplicateKeyError

from app.auth.jwt_service import issue_token_pair
from app.config import get_settings


class FakeRawEventsCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    @staticmethod
    def _matches(doc: dict[str, Any], flt: dict[str, Any]) -> bool:
        for key, want in flt.items():
            have = doc.get(key)
            if isinstance(want, dict) and "$regex" in want:
                if not (isinstance(have, str) and re.search(want["$regex"], have)):
                    return False
            elif have != want:
                return False
        return True

    async def find_one(self, flt: dict[str, Any]) -> dict[str, Any] | None:
        for doc in self.docs:
            if self._matches(doc, flt):
                return deepcopy(doc)
        return None

    def find(self, flt: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        matched = [deepcopy(d) for d in self.docs if self._matches(d, flt)]

        async def _iterate() -> AsyncIterator[dict[str, Any]]:
            for doc in matched:
                yield doc

        return _iterate()

    async def insert_one(self, doc: dict[str, Any]) -> SimpleNamespace:
        if any(d["external_id"] == doc["external_id"] for d in self.docs):
            raise DuplicateKeyError("E11000 duplicate key on external_id")
        stored = {"_id": ObjectId(), **deepcopy(doc)}
        self.docs.append(stored)
        return SimpleNamespace(inserted_id=stored["_id"])

    async def update_one(
        self, flt: dict[str, Any], update: dict[str, Any]
    ) -> SimpleNamespace:
        for doc in self.docs:
            if self._matches(doc, flt):
                doc.update(deepcopy(update["$set"]))
                return SimpleNamespace(matched_count=1)
        return SimpleNamespace(matched_count=0)


def make_pdf(text: str) -> bytes:
    """Smallest valid single-page text PDF (no external libs)."""

    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return out


def make_docx(paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    if table:
        grid = document.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, value in enumerate(row):
                grid.cell(r, c).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def github_signature(body: bytes, secret: str | None = None) -> str:
    """X-Hub-Signature-256 value for `body` (default: the configured secret)."""

    key = (secret or get_settings().github_webhook_secret).encode()
    return "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()


def slack_headers(body: bytes, ts: int | None = None) -> dict[str, str]:
    """Valid Slack signature headers for `body` (default: now)."""

    stamp = str(ts if ts is not None else int(time.time()))
    base = f"v0:{stamp}:".encode() + body
    secret = get_settings().slack_signing_secret.encode()
    sig = "v0=" + hmac.new(secret, base, hashlib.sha256).hexdigest()
    return {
        "X-Slack-Signature": sig,
        "X-Slack-Request-Timestamp": stamp,
        "Content-Type": "application/json",
    }


async def auth_headers() -> dict[str, str]:
    """Bearer header with a freshly issued access token (needs Redis)."""

    pair = await issue_token_pair("user-1", "default", "divya@x.com")
    return {"Authorization": f"Bearer {pair.access_token}"}
