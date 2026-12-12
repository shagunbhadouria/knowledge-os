"""Stable node identifiers shared by the seed script and retrieval.

A Decision written from an event gets its uid from the event's external_id
(app/graph/writer.py). Seeded Decisions have no source event, so they get a
uid derived from their statement instead. Retrieval uses the same function
for a legacy Decision that still has no uid, so a retrieval id is always a
stable identifier and never the statement text.
"""

from __future__ import annotations

from uuid import NAMESPACE_URL, uuid5


def decision_uid_for_statement(statement: str) -> str:
    """Deterministic Decision uid for a seed (or legacy) statement."""

    return uuid5(NAMESPACE_URL, f"omnirag:decision-statement:{statement}").hex


__all__ = ["decision_uid_for_statement"]
