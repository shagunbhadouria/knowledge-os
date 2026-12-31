"""Expertise score helpers for reversible entity merges.

A merge combines the merged Entity's EXPERTISE_IN scores into the surviving
Entity and clears the merged Entity's edges. Undo writes both snapshots back.
Kept separate from merge_undo.py so that module stays under the 300-line cap.
"""

from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.entity_resolution import merge_repository
from app.entity_resolution.merge_repository import ExpertiseRecord


def serialize(records: list[ExpertiseRecord]) -> list[dict[str, Any]]:
    return [{"concept": r.concept, "score": r.score, "count": r.count} for r in records]


def deserialize(raw: list[dict[str, Any]]) -> list[ExpertiseRecord]:
    return [
        ExpertiseRecord(
            concept=str(row["concept"]),
            score=float(row["score"]),
            count=int(row["count"]),
        )
        for row in raw
    ]


def combine(
    kept_raw: list[dict[str, Any]], merged_raw: list[dict[str, Any]]
) -> list[ExpertiseRecord]:
    """Sum scores and counts per concept under the surviving Entity."""

    totals: dict[str, list[float]] = {}
    order: list[str] = []
    for row in [*kept_raw, *merged_raw]:
        concept = str(row["concept"])
        if concept not in totals:
            totals[concept] = [0.0, 0.0]
            order.append(concept)
        totals[concept][0] += float(row["score"])
        totals[concept][1] += int(row["count"])
    return [
        ExpertiseRecord(
            concept=concept,
            score=totals[concept][0],
            count=int(totals[concept][1]),
        )
        for concept in order
    ]


async def apply_combined(
    kept: str,
    merged: str,
    kept_raw: list[dict[str, Any]],
    merged_raw: list[dict[str, Any]],
    driver: AsyncDriver | None,
) -> None:
    """Store combined scores under the surviving Entity; clear the merged one."""

    await merge_repository.replace_entity_expertise(
        kept, combine(kept_raw, merged_raw), driver=driver
    )
    await merge_repository.replace_entity_expertise(merged, [], driver=driver)


async def restore(
    kept: str,
    merged: str,
    kept_raw: list[dict[str, Any]],
    merged_raw: list[dict[str, Any]],
    driver: AsyncDriver | None,
) -> None:
    """Write both Entities' pre-merge expertise scores back."""

    await merge_repository.replace_entity_expertise(
        kept, deserialize(kept_raw), driver=driver
    )
    await merge_repository.replace_entity_expertise(
        merged, deserialize(merged_raw), driver=driver
    )


__all__ = ["apply_combined", "combine", "deserialize", "restore", "serialize"]
