"""Tests for the top-3 contributor approval check."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.intelligence import community_verification
from app.shared.errors import UnauthorizedError


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def data(self) -> list[dict[str, Any]]:
        return self._rows


class _Session:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, *args: Any, **kwargs: Any) -> _Rows:
        return _Rows(self._rows)


class _Driver:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def session(self) -> _Session:
        return _Session(self._rows)


def _claims(name: str, email: str) -> SimpleNamespace:
    return SimpleNamespace(user_id="google-sub-1", email=email, name=name)


async def test_top_three_contributor_may_approve() -> None:
    rows = [
        {"entity": "Priya Sharma", "score": 0.9},
        {"entity": "Arjun Mehta", "score": 0.7},
        {"entity": "Sam Wilson", "score": 0.5},
    ]
    doc = {"subject_entity_id": "MongoDB"}

    with patch("app.database.neo4j.get_driver", return_value=_Driver(rows)):
        await community_verification._enforce_top3(
            doc, _claims("Priya Sharma", "priya@example.com")
        )


async def test_claim_without_name_uses_stored_user_name() -> None:
    rows = [
        {"entity": "Priya Sharma", "score": 0.9},
        {"entity": "Arjun Mehta", "score": 0.7},
        {"entity": "Sam Wilson", "score": 0.5},
    ]
    doc = {"subject_entity_id": "MongoDB"}
    claims = SimpleNamespace(user_id="google-sub-1", email="priya@example.com")

    with (
        patch("app.database.neo4j.get_driver", return_value=_Driver(rows)),
        patch.object(
            community_verification,
            "find_user_name_by_google_sub",
            new=AsyncMock(return_value="Priya Sharma"),
        ),
    ):
        await community_verification._enforce_top3(doc, claims)


async def test_other_user_is_rejected() -> None:
    rows = [
        {"entity": "Priya Sharma", "score": 0.9},
        {"entity": "Arjun Mehta", "score": 0.7},
        {"entity": "Sam Wilson", "score": 0.5},
    ]
    doc = {"subject_entity_id": "MongoDB"}

    with (
        patch("app.database.neo4j.get_driver", return_value=_Driver(rows)),
        pytest.raises(UnauthorizedError) as exc,
    ):
        await community_verification._enforce_top3(
            doc, _claims("Divya Rao", "divya@example.com")
        )

    assert exc.value.message == "Only the top-3 contributors may approve this document."


def test_document_out_includes_subject_person() -> None:
    out = community_verification._document_out(
        {
            "_id": "doc-1",
            "doc_type": "knowledge_transfer",
            "trust_tier": "ai_draft",
            "subject_entity_id": "Priya Sharma",
            "approvals_received": 0,
        }
    )

    assert out.subject_entity_id == "Priya Sharma"
    assert out.approvals_received == 0


def test_document_out_allows_missing_subject_person() -> None:
    out = community_verification._document_out({"_id": "doc-2"})

    assert out.subject_entity_id is None
