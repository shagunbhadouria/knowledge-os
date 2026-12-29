"""Seed data definitions for `make seed` (Blueprint Phase 3 exit criterion).

Blueprint Phase 3 deliverable, verbatim: "Seed script: make seed —
creates 5 Concept nodes, 4 Entity nodes, 3 Decision nodes (1 reversed ~3 months ago,
valid_until set, SUPERSEDES edge), 10 Sources across github/slack/file, 2 Contradictions,
2 unanswered Questions (ask_count 4 each), EXPERTISE_IN edges, 2 AI-draft KTDs in Mongo
(one with 1 approval), embeddings for every seeded node, timestamps spread over 6 months.
Idempotent.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

# Seed timestamps spread over the previous 6 months relative to the seed run
# date. The reversal point is about 3 months back.
# fmt: off
_now = datetime.now(UTC)
_T0 = (_now - timedelta(days=180)).replace(day=15, hour=0, minute=0, second=0, microsecond=0)
_T1 = (_now - timedelta(days=120)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
_T2 = (_now - timedelta(days=90)).replace(day=15, hour=0, minute=0, second=0, microsecond=0)
_T3 = (_now - timedelta(days=60)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
_T4 = (_now - timedelta(days=30)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
# fmt: on
# ruff: noqa: E501

# 5 Concepts per Blueprint 6.2
CONCEPTS: list[dict[str, Any]] = [
    {
        "name": "PostgreSQL",
        "aliases": ["Postgres", "psql"],
        "valid_from": _T0.isoformat(),
        "valid_until": None,  # noqa E501
        "confidence_score": 0.9,
        "source_count": 3,
        "contradiction_count": 2,  # Two contradicting sources about PG vs MG
        "last_confirmed_at": _T3.isoformat(),
    },
    {
        "name": "MongoDB",
        "aliases": ["Mongo"],
        "valid_from": _T0.isoformat(),
        "valid_until": None,
        "confidence_score": 0.85,
        "source_count": 3,
        "contradiction_count": 2,  # Two contradicting sources about PG vs MG
        "last_confirmed_at": _T3.isoformat(),
    },
    {
        "name": "deployment pipeline",
        "aliases": ["CI/CD pipeline", "deploy pipeline"],
        "valid_from": _T0.isoformat(),
        "valid_until": None,
        "confidence_score": 0.7,
        "source_count": 2,
        "contradiction_count": 0,
        "last_confirmed_at": _T0.isoformat(),
    },
    {
        "name": "Google OAuth",
        "aliases": ["OAuth2", "google_login"],
        "valid_from": _T1.isoformat(),
        "valid_until": None,
        "confidence_score": 0.6,
        "source_count": 2,
        "contradiction_count": 0,
        "last_confirmed_at": _T2.isoformat(),
    },
    {
        "name": "JWT auth",
        "aliases": ["JSON Web Token", "token_based_auth"],
        "valid_from": _T2.isoformat(),
        "valid_until": None,
        "confidence_score": 0.5,
        "source_count": 2,
        "contradiction_count": 0,
        "last_confirmed_at": _T4.isoformat(),
    },
]

# 4 Entities per Blueprint 6.2 (with EXPERTISE_IN edges)
ENTITIES: list[dict[str, Any]] = [
    {
        "canonical_name": "Priya Sharma",
        "known_aliases": ["ps2024", "priya_s"],
        "primary_source": "github",
        "contribution_weight": 0.8,
        "expertise_areas": ["PostgreSQL", "MongoDB"],
        "last_active_at": _T3.isoformat(),
        "valid_from": _T0.isoformat(),
    },
    {
        "canonical_name": "Arjun Mehta",
        "known_aliases": ["arjun.m"],
        "primary_source": "slack",
        "contribution_weight": 0.6,
        "expertise_areas": ["deployment pipeline"],
        "last_active_at": _T1.isoformat(),
        "valid_from": _T0.isoformat(),
    },
    {
        "canonical_name": "Divya Rao",
        "known_aliases": ["divya.rao"],
        "primary_source": "file",
        "contribution_weight": 0.3,
        "expertise_areas": [],
        "last_active_at": _T0.isoformat(),
        "valid_from": _T0.isoformat(),
    },
    {
        "canonical_name": "Sam Wilson",
        "known_aliases": ["sam.wilson"],
        "primary_source": "slack",
        "contribution_weight": 0.4,
        "expertise_areas": ["auth systems"],
        "last_active_at": _T2.isoformat(),
        "valid_from": _T1.isoformat(),
    },
]

# 3 Decisions per Blueprint 6.2 (1 reversed ~3 months ago, valid_until set, SUPERSEDES edge)
# Decision 1: Original - Move from PostgreSQL to MongoDB
# Decision 2: Reversed ~3 months ago at _T2 - Use JWT instead of session cookies
# Decision 3: New at reversal point (_T2) - Require Google OAuth 2.0
DECISIONS: list[dict[str, Any]] = [
    {
        "statement": "Move from PostgreSQL to MongoDB for the events service",
        "decided_at": _T1.isoformat(),
        "decided_by": "Priya Sharma",
        "source_url": "https://github.com/shagunbhadouria/knowledge-os/pull/147",
        "status": "active",
        "reversed_at": None,
        "superseded_by": None,
        "valid_from": _T1.isoformat(),
        "valid_until": None,
    },
    {
        # The reversed Decision (~3 months ago at _T2)
        "statement": "Use JWT for auth instead of session cookies",
        "decided_at": _T0.isoformat(),
        "decided_by": "Arjun Mehta",
        "source_url": "https://github.com/shagunbhadouria/knowledge-os/pull/12",
        "status": "superseded",
        "reversed_at": _T2.isoformat(),
        "superseded_by": "Require Google OAuth 2.0 for all authentication",
        "valid_from": _T0.isoformat(),
        "valid_until": _T2.isoformat(),
    },
    {
        # The new Decision created at the reversal point (_T2)
        "statement": "Require Google OAuth 2.0 for all authentication",
        "decided_at": _T2.isoformat(),
        "decided_by": "Arjun Mehta",
        "source_url": "https://github.com/shagunbhadouria/knowledge-os/pull/203",
        "status": "active",
        "reversed_at": None,
        "superseded_by": None,
        "valid_from": _T2.isoformat(),
        "valid_until": None,
    },
]

# 10 Sources across github/slack/file per Blueprint 6.2
# 2 Contradictions tracked via contradiction_count on concepts
SOURCES: list[dict[str, Any]] = [
    {
        "source_type": "github",
        "external_id": "seed-pr-147",
        "url": "https://github.com/shagunbhadouria/knowledge-os/pull/147",
        "author_id": "Priya Sharma",
        "content_preview": "Switch events service from PostgreSQL to MongoDB for schema flexibility",
        "ingested_at": _T1.isoformat(),
        "privacy_level": "internal_knowledge",
    },
    {
        "source_type": "slack",
        "external_id": "seed-slack-0001",
        "url": None,
        "author_id": "Arjun Mehta",
        "content_preview": "Going with JWT for auth, session cookies won't scale across services",
        "ingested_at": _T0.isoformat(),
        "privacy_level": "internal_knowledge",
    },
    {
        "source_type": "github",
        "external_id": "seed-pr-12",
        "url": "https://github.com/shagunbhadouria/knowledge-os/pull/12",
        "author_id": "Arjun Mehta",
        "content_preview": "Add JWT middleware to all protected routes",
        "ingested_at": _T0.isoformat(),
        "privacy_level": "internal_knowledge",
    },
    {
        "source_type": "file",
        "external_id": "seed-file-os-notes",
        "url": None,
        "author_id": "Divya Rao",
        "content_preview": "Operating systems lecture notes: process scheduling, deadlocks",
        "ingested_at": _T0.isoformat(),
        "privacy_level": "public_knowledge",
    },
    {
        "source_type": "slack",
        "external_id": "seed-slack-0002",
        "url": None,
        "author_id": "Priya Sharma",
        "content_preview": "MongoDB migration is done, PostgreSQL instance can be decommissioned",
        "ingested_at": _T2.isoformat(),
        "privacy_level": "internal_knowledge",
    },
    {
        "source_type": "github",
        "external_id": "seed-pr-203",
        "url": "https://github.com/shagunbhadouria/knowledge-os/pull/203",
        "author_id": "Arjun Mehta",
        "content_preview": "Migrate auth from session cookies to Google OAuth 2.0 for scalability",
        "ingested_at": _T2.isoformat(),
        "privacy_level": "internal_knowledge",
    },
    {
        "source_type": "file",
        "external_id": "seed-file-architecture",
        "url": None,
        "author_id": "Arjun Mehta",
        "content_preview": "Architecture decision: move from monolith to microservices for scalability",
        "ingested_at": _T0.isoformat(),
        "privacy_level": "internal_knowledge",
    },
    {
        "source_type": "slack",
        "external_id": "seed-slack-0003",
        "url": None,
        "author_id": "Divya Rao",
        "content_preview": "PostgreSQL is still the right choice for transactional consistency",
        "ingested_at": _T1.isoformat(),
        "privacy_level": "internal_knowledge",
    },
    {
        "source_type": "file",
        "external_id": "seed-file-exam-notes",
        "url": None,
        "author_id": "Divya Rao",
        "content_preview": "Exam prep: dynamic programming concepts and practice problems",
        "ingested_at": _T3.isoformat(),
        "privacy_level": "public_knowledge",
    },
    {
        "source_type": "file",
        "external_id": "seed-file-meeting-notes",
        "url": None,
        "author_id": "Arjun Mehta",
        "content_preview": "Sprint planning: decide on Go vs Node.js for new service",
        "ingested_at": _T4.isoformat(),
        "privacy_level": "internal_knowledge",
    },
]

# 2 unanswered Questions per Blueprint 6.2 (ask_count 4 each). These are
# what GET /gaps surfaces: ask_count 4 is above GAP_ASK_COUNT_THRESHOLD (3).
# uid is the natural key (schema.py: Question.uid IS UNIQUE); asked_by uses
# the Blueprint 2.3 shape "entity id" and points at a seeded Entity.
QUESTIONS: list[dict[str, Any]] = [
    {
        "uid": "seed-question-1",
        "text": "How do we rotate the JWT signing keys without downtime?",
        "asked_by": "Divya Rao",
        "asked_at": _T3.isoformat(),
        "answered": False,
        "answer_source_id": None,
        "ask_count": 4,
    },
    {
        "uid": "seed-question-2",
        "text": "Which team owns the deployment pipeline rollback runbook?",
        "asked_by": "Sam Wilson",
        "asked_at": _T4.isoformat(),
        "answered": False,
        "answer_source_id": None,
        "ask_count": 4,
    },
]
