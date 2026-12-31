"""Reversible entity merges (Blueprint Phase 6 deliverable: "Merge undo —
every entity merge is a reversible graph event").

Two invariants make undo actually possible, and both are enforced here
rather than assumed:

1. **Merging never destroys a node.** `repository.merge_entities` only adds
   an ALIAS_OF relationship; the merged Entity keeps its own canonical
   name, sources and relationships. Undo therefore has something to
   un-merge.
2. **The merge is recorded before it is applied.** The MongoDB document is
   inserted first, then the graph write. A crash in between leaves an
   undoable record of a merge that did not happen (undo is a no-op) rather
   than an applied merge with no record of it. The reverse order would leave
   silently irreversible state, which is what the deliverable forbids.

The one thing a merge *does* rewrite is the kept Entity's `known_aliases`:
after merging, "Ps2024" must resolve to "Priya Sharma", so the merged
identity's surface form is appended. That append is what undo restores from
the snapshot — nothing else about either node changes.

MongoDB is the source of truth for "did this merge happen" because the
ALIAS_OF relationship alone cannot answer "when, at what confidence, by
which stage, and was it undone".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from neo4j import AsyncDriver

from app.database.mongodb import get_entity_merges_collection
from app.entity_resolution import merge_expertise, merge_repository, repository
from app.entity_resolution.stage1_lexical import normalize_name
from app.shared.errors import NotFoundError
from app.shared.logger import get_logger

logger = get_logger(__name__)


def _utc(value: Any) -> datetime:
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise TypeError(f"unsupported timestamp: {value!r}")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _utc_opt(value: Any) -> datetime | None:
    return None if value is None else _utc(value)


@dataclass(frozen=True)
class MergeEvent:
    """One recorded merge, as stored in MongoDB."""

    merge_id: str
    kept_canonical_name: str
    merged_canonical_name: str
    merge_confidence: float
    resolution_stage: str
    merged_at: datetime
    kept_aliases_before: list[str]
    merged_aliases_before: list[str]
    undone_at: datetime | None = None
    kept_expertise_before: list[dict[str, Any]] | None = None
    merged_expertise_before: list[dict[str, Any]] | None = None

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> MergeEvent:
        """Build from a Motor document. `_id` is deliberately dropped: the
        stable public identifier is `merge_id`, not Mongo's ObjectId."""

        return cls(
            merge_id=str(document["merge_id"]),
            kept_canonical_name=str(document["kept_canonical_name"]),
            merged_canonical_name=str(document["merged_canonical_name"]),
            merge_confidence=float(document["merge_confidence"]),
            resolution_stage=str(document["resolution_stage"]),
            merged_at=_utc(document["merged_at"]),
            kept_aliases_before=list(document["kept_aliases_before"]),
            merged_aliases_before=list(document["merged_aliases_before"]),
            undone_at=_utc_opt(document.get("undone_at")),
            kept_expertise_before=document.get("kept_expertise_before"),
            merged_expertise_before=document.get("merged_expertise_before"),
        )


async def _merge_snapshots(
    kept_canonical_name: str,
    merged_canonical_name: str,
    driver: AsyncDriver | None,
) -> tuple[Any, Any]:
    """Load both entities or raise NotFoundError for a missing one."""

    kept = await merge_repository.get_entity_snapshot(
        kept_canonical_name, driver=driver
    )
    merged = await merge_repository.get_entity_snapshot(
        merged_canonical_name, driver=driver
    )
    if kept is None:
        raise NotFoundError(f"Entity {kept_canonical_name!r} does not exist.")
    if merged is None:
        raise NotFoundError(f"Entity {merged_canonical_name!r} does not exist.")
    return kept, merged


async def _insert_merge_record(event: MergeEvent) -> None:
    """Write the MongoDB record that makes the merge reversible."""

    await get_entity_merges_collection().insert_one(
        {
            "merge_id": event.merge_id,
            "kept_canonical_name": event.kept_canonical_name,
            "merged_canonical_name": event.merged_canonical_name,
            "merge_confidence": event.merge_confidence,
            "resolution_stage": event.resolution_stage,
            "merged_at": event.merged_at,
            "kept_aliases_before": event.kept_aliases_before,
            "merged_aliases_before": event.merged_aliases_before,
            "kept_expertise_before": event.kept_expertise_before,
            "merged_expertise_before": event.merged_expertise_before,
            "undone_at": None,
        }
    )


async def _apply_merge(event: MergeEvent, driver: AsyncDriver | None) -> None:
    """Add ALIAS_OF, append the alias, and combine expertise scores."""

    await repository.merge_entities(
        event.kept_canonical_name,
        event.merged_canonical_name,
        merge_confidence=event.merge_confidence,
        resolution_stage=event.resolution_stage,
        driver=driver,
    )
    if event.merged_canonical_name not in event.kept_aliases_before:
        await merge_repository.restore_known_aliases(
            event.kept_canonical_name,
            [*event.kept_aliases_before, event.merged_canonical_name],
            driver=driver,
        )
    if (
        event.kept_expertise_before is not None
        and event.merged_expertise_before is not None
    ):
        await merge_expertise.apply_combined(
            event.kept_canonical_name,
            event.merged_canonical_name,
            event.kept_expertise_before,
            event.merged_expertise_before,
            driver,
        )


async def record_merge(
    kept_canonical_name: str,
    merged_canonical_name: str,
    *,
    merge_confidence: float,
    resolution_stage: str,
    driver: AsyncDriver | None = None,
) -> MergeEvent:
    """Merge two Entity identities and record the event reversibly."""

    if normalize_name(kept_canonical_name) == normalize_name(merged_canonical_name):
        raise ValueError("cannot merge an entity with itself")

    kept, merged = await _merge_snapshots(
        kept_canonical_name, merged_canonical_name, driver
    )
    event = MergeEvent(
        merge_id=str(uuid4()),
        kept_canonical_name=kept.canonical_name,
        merged_canonical_name=merged.canonical_name,
        merge_confidence=merge_confidence,
        resolution_stage=resolution_stage,
        merged_at=datetime.now(UTC),
        kept_aliases_before=list(kept.known_aliases),
        merged_aliases_before=list(merged.known_aliases),
        kept_expertise_before=(
            None
            if kept.expertise is None
            else merge_expertise.serialize(kept.expertise)
        ),
        merged_expertise_before=(
            None
            if merged.expertise is None
            else merge_expertise.serialize(merged.expertise)
        ),
    )

    await _insert_merge_record(event)
    await _apply_merge(event, driver)
    logger.info(
        "entity_resolution.merge_recorded",
        merge_id=event.merge_id,
        kept=event.kept_canonical_name,
        merged=event.merged_canonical_name,
        stage=resolution_stage,
        confidence=merge_confidence,
    )
    return event


async def get_merge(merge_id: str, *, driver: AsyncDriver | None = None) -> MergeEvent:
    """Fetch one merge event by its public id."""

    document = await get_entity_merges_collection().find_one({"merge_id": merge_id})
    if document is None:
        raise NotFoundError(f"Merge {merge_id!r} does not exist.")
    return MergeEvent.from_document(document)


async def _restore_expertise(event: MergeEvent, driver: AsyncDriver | None) -> None:
    if event.kept_expertise_before is None or event.merged_expertise_before is None:
        return
    await merge_expertise.restore(
        event.kept_canonical_name,
        event.merged_canonical_name,
        event.kept_expertise_before,
        event.merged_expertise_before,
        driver,
    )


async def undo_merge(merge_id: str, *, driver: AsyncDriver | None = None) -> MergeEvent:
    """Undo a merge: delete ALIAS_OF, restore aliases, mark undone.

    Idempotent by contract: undoing an already-undone merge returns the
    existing event unchanged instead of failing, because "make sure this is
    undone" is the operation a caller actually wants (and a retried webhook
    must not 500).
    """

    event = await get_merge(merge_id)
    if event.undone_at is not None:
        logger.info("entity_resolution.undo_noop", merge_id=merge_id)
        return event

    deleted_relationship = await merge_repository.delete_alias_of(
        event.merged_canonical_name, event.kept_canonical_name, driver=driver
    )
    await merge_repository.restore_known_aliases(
        event.kept_canonical_name, event.kept_aliases_before, driver=driver
    )
    await _restore_expertise(event, driver)

    undone_at = datetime.now(UTC)
    await get_entity_merges_collection().update_one(
        {"merge_id": merge_id}, {"$set": {"undone_at": undone_at}}
    )

    logger.info(
        "entity_resolution.merge_undone",
        merge_id=merge_id,
        deleted_relationship=deleted_relationship,
    )
    return MergeEvent(
        merge_id=event.merge_id,
        kept_canonical_name=event.kept_canonical_name,
        merged_canonical_name=event.merged_canonical_name,
        merge_confidence=event.merge_confidence,
        resolution_stage=event.resolution_stage,
        merged_at=event.merged_at,
        kept_aliases_before=event.kept_aliases_before,
        merged_aliases_before=event.merged_aliases_before,
        undone_at=undone_at,
        kept_expertise_before=event.kept_expertise_before,
        merged_expertise_before=event.merged_expertise_before,
    )


async def list_merges(*, limit: int = 50) -> list[MergeEvent]:
    """Most recent merges first — the audit view (and what an integration
    test asserts against)."""

    cursor = get_entity_merges_collection().find({}).sort("merged_at", -1).limit(limit)
    return [MergeEvent.from_document(document) async for document in cursor]
