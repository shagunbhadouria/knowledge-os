"""Neo4j queries that merge undo needs (Blueprint Phase 6, Rule R-48 layer 3).

Split out of app.entity_resolution.repository (128 lines before Phase 6,
and Phase 6 already added the Stage 3 read to it) rather than grown into a
300+ line module — Rule R-16. This module owns only the alias-graph
mechanics; the *decision* to merge lives in resolver.py, the reversible
*event recording* in merge_undo.py, and the plain ALIAS_OF write in
repository.merge_entities.

The direction convention is the one repository.merge_entities already
uses and Blueprint 2.3 documents: `(merged)-[:ALIAS_OF]->(kept)`, i.e. the
arrow points at the canonical identity.
"""

from __future__ import annotations

from dataclasses import dataclass

from neo4j import AsyncDriver

from app.database.neo4j import get_driver


@dataclass(frozen=True)
class ExpertiseRecord:
    """One EXPERTISE_IN score for an Entity and a Concept."""

    concept: str
    score: float
    count: int


@dataclass(frozen=True)
class MergeTarget:
    """The pre-merge state of one Entity node, as undo needs it back.

    `expertise` is None when the graph did not report it (older callers /
    mocked snapshots); a merge then leaves expertise edges untouched.
    """

    canonical_name: str
    known_aliases: list[str]
    expertise: list[ExpertiseRecord] | None = None


async def get_entity_snapshot(
    canonical_name: str, *, driver: AsyncDriver | None = None
) -> MergeTarget | None:
    """Snapshot an Entity's canonical name + aliases, or None if absent.

    Undo restores exactly this: the alias list is what a merge would
    otherwise rewrite, so it is what a snapshot must capture. Neo4j's driver
    returns a list here directly; no temporal coercion is involved because
    neither field is a datetime.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (e:Entity {canonical_name: $canonical_name}) "
            "RETURN e.canonical_name AS canonical_name, "
            "e.known_aliases AS known_aliases, "
            "[(e)-[r:EXPERTISE_IN]->(c:Concept) | "
            " {concept: c.name, "
            "  score: coalesce(r.contribution_score, 0.0), "
            "  count: coalesce(r.contribution_count, 0)}] AS expertise",
            canonical_name=canonical_name,
        )
        record = await result.single()

    if record is None:
        return None
    aliases = record["known_aliases"] or []
    raw_expertise = record.get("expertise") if hasattr(record, "get") else None
    expertise: list[ExpertiseRecord] | None = None
    if isinstance(raw_expertise, list):
        expertise = [
            ExpertiseRecord(
                concept=str(row["concept"]),
                score=float(row["score"]),
                count=int(row["count"]),
            )
            for row in raw_expertise
            if isinstance(row, dict)
        ]
    return MergeTarget(
        canonical_name=str(record["canonical_name"]),
        known_aliases=[str(alias) for alias in aliases],
        expertise=expertise,
    )


async def find_alias_root(
    canonical_name: str, *, driver: AsyncDriver | None = None
) -> str:
    """Follow ALIAS_OF to the canonical identity, or return the input.

    This is the "follow ALIAS_OF when writing" decision (CHANGELOG, Phase
    6a): a merge never deletes or relabels the merged node, so every
    downstream write (AUTHORED, EXPERTISE_IN) must land on the canonical
    node, not on whichever alias the source happened to use. Following the
    chain (`*0..`) instead of one hop matters because merges can be
    chained: A -> B -> C must resolve A to C.

    Self-terminating: a cycle would still return a node, and Neo4j bounds
    the traversal at MERGE_ALIAS_MAX_DEPTH.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (e:Entity {canonical_name: $canonical_name}) "
            "MATCH path = (e)-[:ALIAS_OF*0..5]->(root:Entity) "
            "WHERE NOT (root)-[:ALIAS_OF]->() "
            "RETURN root.canonical_name AS root "
            "ORDER BY length(path) ASC LIMIT 1",
            canonical_name=canonical_name,
        )
        record = await result.single()

    if record is None:
        return canonical_name
    return str(record["root"])


async def replace_entity_expertise(
    canonical_name: str,
    records: list[ExpertiseRecord],
    *,
    driver: AsyncDriver | None = None,
) -> None:
    """Replace an Entity's EXPERTISE_IN edges with exactly `records`.

    Used by merge to store the combined scores under the surviving Entity
    and by undo to restore both Entities' original scores.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (e:Entity {canonical_name: $canonical_name})"
            "-[r:EXPERTISE_IN]->(:Concept) DELETE r",
            canonical_name=canonical_name,
        )
        for record in records:
            await session.run(
                "MATCH (e:Entity {canonical_name: $canonical_name}) "
                "MATCH (c:Concept {name: $concept}) "
                "MERGE (e)-[r:EXPERTISE_IN]->(c) "
                "SET r.contribution_score = $score, "
                "    r.contribution_count = $count",
                canonical_name=canonical_name,
                concept=record.concept,
                score=record.score,
                count=record.count,
            )


async def delete_alias_of(
    merged_canonical_name: str,
    kept_canonical_name: str,
    *,
    driver: AsyncDriver | None = None,
) -> bool:
    """Delete the ALIAS_OF relationship between two entities.

    Returns True if a relationship was deleted, False if none existed —
    undo is idempotent and must not claim it changed something it did not.
    """

    driver = driver or get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH (merged:Entity {canonical_name: $merged})"
            "-[r:ALIAS_OF]->"
            "(kept:Entity {canonical_name: $kept}) "
            "DELETE r RETURN count(r) AS deleted",
            merged=merged_canonical_name,
            kept=kept_canonical_name,
        )
        record = await result.single()

    return bool(record and record["deleted"] > 0)


async def restore_known_aliases(
    canonical_name: str,
    known_aliases: list[str],
    *,
    driver: AsyncDriver | None = None,
) -> None:
    """Write an Entity's alias list back to a snapshot value."""

    driver = driver or get_driver()
    async with driver.session() as session:
        await session.run(
            "MATCH (e:Entity {canonical_name: $canonical_name}) "
            "SET e.known_aliases = $known_aliases",
            canonical_name=canonical_name,
            known_aliases=known_aliases,
        )
