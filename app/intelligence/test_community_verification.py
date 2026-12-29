"""Tests for the top-3 contributor approval check."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from bson import ObjectId

from app.intelligence import community_verification
from app.shared.errors import AlreadyApprovedError, NotFoundError, UnauthorizedError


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
        {
            "entity": "Priya Sharma",
            "aliases": ["priya@example.com"],
            "score": 0.9,
        },
        {"entity": "Arjun Mehta", "score": 0.7},
        {"entity": "Sam Wilson", "score": 0.5},
    ]
    doc = {"subject_entity_id": "MongoDB"}

    with (
        patch("app.database.neo4j.get_driver", return_value=_Driver(rows)),
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
    ):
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
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
        pytest.raises(UnauthorizedError),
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
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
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


class _FakeCollection:
    """In-memory stand-in for the generated_documents collection."""

    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc

    def _matches(self, query: dict[str, Any]) -> bool:
        if query.get("_id") != self.doc.get("_id"):
            return False
        condition = query.get("verification_requests.user_id")
        if isinstance(condition, dict):
            used = [
                item.get("user_id")
                for item in self.doc.get("verification_requests", [])
            ]
            return condition.get("$ne") not in used
        return True

    async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        return dict(self.doc) if self._matches(query) else None

    async def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        return_document: Any = None,
    ) -> dict[str, Any] | None:
        del return_document
        if not self._matches(query):
            return None
        for key, value in update.get("$set", {}).items():
            self.doc[key] = value
        for key, value in update.get("$inc", {}).items():
            self.doc[key] = self.doc.get(key, 0) + value
        for key, value in update.get("$push", {}).items():
            self.doc.setdefault(key, []).append(value)
        return dict(self.doc)

    async def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> None:
        if not self._matches(query):
            return
        for key, value in update.get("$set", {}).items():
            self.doc[key] = value


def _document(approvals: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    requests = approvals or []
    return {
        "_id": ObjectId(),
        "doc_type": "knowledge_transfer",
        "subject_entity_id": "Priya Sharma",
        "content": "Full KTD text.",
        "trust_tier": "ai_draft",
        "verification_requests": requests,
        "approvals_required": 2,
        "approvals_received": len(requests),
        "verified_at": None,
    }


_TOP_ROWS = [
    {
        "entity": "Priya Sharma",
        "aliases": ["priya@omnirag.local", "priya@example.com"],
        "score": 220.0,
    },
    {
        "entity": "Divya Rao",
        "aliases": ["divya@omnirag.local", "divya@example.com"],
        "score": 40.0,
    },
]


def _request() -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(request_id="req-1"))


def _user(user_id: str, name: str, email: str) -> SimpleNamespace:
    return SimpleNamespace(user_id=user_id, name=name, email=email)


async def _approve(
    collection: _FakeCollection,
    claims: SimpleNamespace,
    doc_id: str,
) -> Any:
    with (
        patch.object(
            community_verification,
            "get_generated_documents_collection",
            return_value=collection,
        ),
        patch("app.database.neo4j.get_driver", return_value=_Driver(_TOP_ROWS)),
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
    ):
        route = community_verification.approve_document.__wrapped__
        return await route(_request(), SimpleNamespace(), claims, doc_id)


async def test_first_approval_returns_one_of_two() -> None:
    doc = _document()
    collection = _FakeCollection(doc)
    claims = _user("priya-sharma-local", "Priya Sharma", "priya@omnirag.local")

    response = await _approve(collection, claims, str(doc["_id"]))

    assert response.data.approvals_received == 1
    assert response.data.verified is False
    assert response.data.document.approvals_received == 1
    assert response.data.document.trust_tier == "ai_draft"


async def test_second_distinct_person_marks_document_community_verified() -> None:
    doc = _document(
        [{"user_id": "priya-sharma-local", "approved_at": "2026-01-01T00:00:00Z"}]
    )
    collection = _FakeCollection(doc)
    claims = _user("divya-rao-local", "Divya Rao", "divya@omnirag.local")

    response = await _approve(collection, claims, str(doc["_id"]))

    assert response.data.approvals_received == 2
    assert response.data.verified is True
    assert response.data.document.trust_tier == "community_verified"
    assert response.data.document.verified_at is not None
    assert [item["user_id"] for item in doc["verification_requests"]] == [
        "priya-sharma-local",
        "divya-rao-local",
    ]


async def test_same_person_twice_raises_already_approved() -> None:
    doc = _document()
    collection = _FakeCollection(doc)
    claims = _user("priya-sharma-local", "Priya Sharma", "priya@omnirag.local")
    doc_id = str(doc["_id"])

    await _approve(collection, claims, doc_id)
    with pytest.raises(AlreadyApprovedError) as exc:
        await _approve(collection, claims, doc_id)

    assert exc.value.code == "ALREADY_APPROVED"
    assert exc.value.message == "User has already approved this document"
    assert doc["approvals_received"] == 1
    assert len(doc["verification_requests"]) == 1


async def test_same_display_name_different_user_id_raises_already_approved() -> None:
    """Approvals are matched by display name, not only by user id."""

    doc = _document(
        [
            {
                "user_id": "other-account",
                "approved_at": "2026-01-01T00:00:00Z",
                "approver_name": "Priya Sharma",
            }
        ]
    )
    collection = _FakeCollection(doc)
    claims = _user("priya-sharma-local", "Priya Sharma", "priya@omnirag.local")
    doc_id = str(doc["_id"])

    with pytest.raises(AlreadyApprovedError) as exc:
        await _approve(collection, claims, doc_id)

    assert exc.value.code == "ALREADY_APPROVED"
    assert exc.value.message == "User has already approved this document"
    assert doc["approvals_received"] == 1


async def test_non_top_three_user_is_refused_with_existing_message() -> None:
    doc = _document()
    collection = _FakeCollection(doc)
    claims = _user("google-sub-1", "Shagun Bhadouria", "shagun@example.com")

    with pytest.raises(UnauthorizedError) as exc:
        await _approve(collection, claims, str(doc["_id"]))

    assert exc.value.message == "Only the top-3 contributors may approve this document."
    assert doc["approvals_received"] == 0


async def test_get_document_returns_full_text_and_approvers() -> None:
    approved_at = "2026-01-02T03:04:05+00:00"
    doc = _document([{"user_id": "priya-sharma-local", "approved_at": approved_at}])
    collection = _FakeCollection(doc)
    claims = _user("viewer-1", "Viewer", "viewer@example.com")

    with (
        patch.object(
            community_verification,
            "get_generated_documents_collection",
            return_value=collection,
        ),
        patch.object(
            community_verification,
            "find_user_name_by_google_sub",
            new=AsyncMock(return_value="Priya Sharma"),
        ),
    ):
        route = community_verification.get_document.__wrapped__
        response = await route(_request(), SimpleNamespace(), claims, str(doc["_id"]))

    assert response.data.content == "Full KTD text."
    assert response.data.approvals_required == 2
    assert len(response.data.approvals) == 1
    approval = response.data.approvals[0]
    assert approval.user_id == "priya-sharma-local"
    assert approval.approver_name == "Priya Sharma"
    assert approval.approved_at == approved_at
    assert response.data.document.id == str(doc["_id"])


class _QueryRecorder:
    """Driver stand-in that records the Cypher passed to run()."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    def session(self) -> _QueryRecorder:
        return self

    async def __aenter__(self) -> _QueryRecorder:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def run(self, query: str, **kwargs: Any) -> _Rows:
        del kwargs
        self.queries.append(query)
        return _Rows(_TOP_ROWS)


async def test_top_three_query_ranks_all_contributors_to_subject_concepts() -> None:
    recorder = _QueryRecorder()
    with (
        patch("app.database.neo4j.get_driver", return_value=recorder),
        patch.object(
            community_verification,
            "find_linked_entity_by_google_sub",
            new=AsyncMock(return_value=""),
        ),
    ):
        await community_verification._enforce_top3(
            {"subject_entity_id": "Priya Sharma"},
            _claims("Divya Rao", "divya@example.com"),
        )

    query = recorder.queries[0]
    assert "MATCH (e:Entity)-[r:EXPERTISE_IN]->(c)" in query
    assert "sum(r.contribution_score)" in query


async def test_get_document_unknown_id_raises_not_found() -> None:
    doc = _document()
    collection = _FakeCollection(doc)
    claims = _user("viewer-1", "Viewer", "viewer@example.com")

    with patch.object(
        community_verification,
        "get_generated_documents_collection",
        return_value=collection,
    ):
        route = community_verification.get_document.__wrapped__
        with pytest.raises(NotFoundError):
            await route(_request(), SimpleNamespace(), claims, str(ObjectId()))
