from __future__ import annotations

from typing import Any

from neo4j import AsyncDriver

from app.database.neo4j import get_driver
from app.database.schema import apply_schema
from app.database.seeds.data import (
    _T1,
    _T2,
    _T3,
    CONCEPTS,
    DECISIONS,
    ENTITIES,
    QUESTIONS,
    SOURCES,
)
from app.shared.logger import get_logger
from app.shared.node_ids import decision_uid_for_statement

logger = get_logger(__name__)
_MENTIONED_IN = [
    ("seed-pr-147", "PostgreSQL"),
    ("seed-pr-147", "MongoDB"),
    ("seed-slack-0001", "JWT auth"),
    ("seed-slack-0002", "MongoDB"),
    ("seed-pr-203", "Google OAuth"),
    ("seed-slack-0003", "PostgreSQL"),
    ("seed-file-architecture", "deployment pipeline"),
]
_MERGE_MENTIONED_IN = (
    "MATCH (s:Source {external_id: $eid}) "
    "MATCH (c:Concept {name: $cname}) "
    "MERGE (s)-[r:MENTIONED_IN]->(c) "
    "SET r.mentioned_at = datetime($ma)"
)
_CONTRADICTIONS = [
    ("cross_source_choice", "PostgreSQL vs MongoDB", ["PostgreSQL", "MongoDB"]),
    ("cross_source_ownership", "deployment pipeline owners", ["deployment pipeline"]),
]
_MERGE_CONTRAD = (
    "MERGE (x:Contradiction {contradiction_key: $key}) "
    "SET x.type = $ct, x.description = $desc, "
    "    x.detected_at = datetime($da), x.resolved = false "
    "WITH x MATCH (c:Concept) WHERE c.name IN $cns "
    "MERGE (x)-[r:CONTRADICTS]->(c)"
)


_MERGE_CONCEPT = """MERGE (c:Concept {name: $name})
SET c.aliases = $aliases,
    c.valid_from = datetime($valid_from),
    c.valid_until = CASE WHEN $valid_until IS NULL
        THEN NULL ELSE datetime($valid_until) END,
    c.confidence_score = $confidence_score,
    c.source_count = $source_count,
    c.contradiction_count = $contradiction_count,
    c.last_confirmed_at = datetime($last_confirmed_at)"""

_MERGE_ENTITY = """MERGE (e:Entity {canonical_name: $canonical_name})
SET e.known_aliases = $known_aliases,
    e.primary_source = $primary_source,
    e.contribution_weight = $contribution_weight,
    e.expertise_areas = $expertise_areas,
    e.last_active_at = datetime($last_active_at),
    e.valid_from = datetime($valid_from)"""

_MERGE_DECISION = """MERGE (d:Decision {statement: $statement})
SET d.uid = $uid,
    d.decided_at = datetime($decided_at),
    d.decided_by = $decided_by,
    d.source_url = $source_url,
    d.status = $status,
    d.reversed_at = CASE WHEN $reversed_at IS NULL
        THEN NULL ELSE datetime($reversed_at) END,
    d.superseded_by = $superseded_by,
    d.valid_from = datetime($valid_from),
    d.valid_until = CASE WHEN $valid_until IS NULL
        THEN NULL ELSE datetime($valid_until) END
WITH d
MATCH (e:Entity {canonical_name: $decided_by})
MERGE (e)-[r:DECIDED]->(d)
SET r.decided_at = datetime($decided_at),
    r.confidence = 0.9"""

_MERGE_SOURCE = """MERGE (s:Source {external_id: $external_id})
SET s.source_type = $source_type,
    s.url = $url,
    s.author_id = $author_id,
    s.content_preview = $content_preview,
    s.ingested_at = datetime($ingested_at),
    s.privacy_level = $privacy_level
WITH s
MATCH (e:Entity {canonical_name: $author_id})
MERGE (e)-[r:AUTHORED]->(s)
SET r.authored_at = datetime($ingested_at),
    r.source_type = $source_type"""

# uid is the unique key (schema.py: FOR (q:Question) REQUIRE q.uid IS UNIQUE),
# so re-running `make seed` updates the same two questions in place. These
# are the nodes GET /gaps lists once ask_count is above the threshold.
_MERGE_QUESTION = """MERGE (q:Question {uid: $uid})
SET q.text = $text,
    q.asked_by = $asked_by,
    q.asked_at = datetime($asked_at),
    q.answered = $answered,
    q.answer_source_id = $answer_source_id,
    q.ask_count = $ask_count"""

# Causal links between the seed Decision and the Concepts it affects -
# this is what lets Phase 7's graph expansion and Phase 8's
# CausalInferenceSpecialist have a real CAUSED chain to traverse for
# the "why did we move away from PostgreSQL" demo query (Blueprint
# 2.1's own worked example).
_CAUSAL_LINKS: list[tuple[str, str]] = [
    ("Move from PostgreSQL to MongoDB for the events service", "MongoDB"),
    ("Move from PostgreSQL to MongoDB for the events service", "PostgreSQL"),
]

_MERGE_CAUSED = """MATCH (d:Decision {statement: $statement})
MATCH (c:Concept {name: $concept_name})
MERGE (d)-[r:CAUSED]->(c)
SET r.established_at = d.valid_from,
    r.confidence = 0.85"""

# Reversal link: which new Decision supersedes which old one. Mirrors
# _CAUSAL_LINKS' shape deliberately - same pattern, same MERGE style,
# so this isn't a new concept in the file, just the missing half of
# temporal reversal (Blueprint 2.3: "create a new Decision node..."
# and a SUPERSEDES relationship pointing to the old node").
_SUPERSEDES_LINKS: list[tuple[str, str]] = [
    (
        "Require Google OAuth 2.0 for all authentication",
        "Use JWT for auth instead of session cookies",
    ),  # noqa: E501
]

_MERGE_SUPERSEDES = 'MATCH (new:Decision {statement: $new_statement})\nMATCH (old:Decision {statement: $old_statement})\nMERGE (new)-[r:SUPERSEDES]->(old)\nSET r.superseded_at = old.valid_until,\n    r.reason = "Reversal seeded for Phase 3 temporal validity testing"'  # noqa: E501

_MERGE_EXPERTISE_IN = """MATCH (e:Entity {canonical_name: $entity_name})
MATCH (c:Concept {name: $concept_name})
MERGE (e)-[r:EXPERTISE_IN]->(c)
SET r.contribution_score = $contribution_score,
    r.contribution_count = $contribution_count,
    r.last_contribution_at = datetime($last_contribution_at)"""

# EXPERTISE_IN edges: Entity -> Concept contributions.
# Idempotent MERGE, parameterised Cypher. Uses ONLY concepts that exist
# in the seed: PostgreSQL, MongoDB, Google OAuth, JWT auth, deployment pipeline.
# Scores use the same 0-100 scale as live writes (EXPERTISE_SCORE_MAX).
_EXPERTISE_IN_EDGES = [
    ("Priya Sharma", "PostgreSQL", 90.0, 3, _T3),
    ("Priya Sharma", "MongoDB", 70.0, 2, _T2),
    ("Priya Sharma", "Google OAuth", 60.0, 1, _T1),
    ("Arjun Mehta", "JWT auth", 80.0, 4, _T1),
    ("Arjun Mehta", "deployment pipeline", 70.0, 3, _T2),
    ("Sam Wilson", "JWT auth", 50.0, 2, _T2),
    ("Divya Rao", "Google OAuth", 40.0, 1, _T1),
]


async def _write_nodes(session: Any) -> None:
    """Write Concept, Entity, Decision, Source and Question nodes."""
    for concept in CONCEPTS:
        await session.run(_MERGE_CONCEPT, **concept)
    logger.info("seed.concepts_written", count=len(CONCEPTS))
    for entity in ENTITIES:
        await session.run(_MERGE_ENTITY, **entity)
    logger.info("seed.entities_written", count=len(ENTITIES))
    for decision in DECISIONS:
        await session.run(
            _MERGE_DECISION,
            **decision,
            uid=decision_uid_for_statement(decision["statement"]),
        )
    logger.info("seed.decisions_written", count=len(DECISIONS))
    for source in SOURCES:
        await session.run(_MERGE_SOURCE, **source)
    logger.info("seed.sources_written", count=len(SOURCES))
    for question in QUESTIONS:
        await session.run(_MERGE_QUESTION, **question)
    logger.info("seed.questions_written", count=len(QUESTIONS))


async def _write_embeddings() -> None:
    """Insert concept embeddings that do not exist yet (DEBT-008)."""
    from app.database.mongo_repository import (
        insert_embedding,
    )
    from app.entity_resolution.stage2_semantic import get_embedding_model

    for concept in CONCEPTS:
        cn = concept["name"]
        v = get_embedding_model().encode(cn, normalize_embeddings=True).tolist()
        await insert_embedding(
            raw_event_id=concept.get("external_id", "seed"),
            neo4j_node_id=f"concept:{cn}",
            node_type="Concept",
            content_text=cn,
            embedding=v,
        )
    from app.shared.node_ids import decision_uid_for_statement

    for decision in DECISIONS:
        uid = decision_uid_for_statement(decision["statement"])
        v = (
            get_embedding_model()
            .encode(decision["statement"], normalize_embeddings=True)
            .tolist()
        )
        await insert_embedding(
            raw_event_id="seed",
            neo4j_node_id=f"decision:{uid}",
            node_type="Decision",
            content_text=decision["statement"],
            embedding=v,
        )
    for source in SOURCES:
        v = (
            get_embedding_model()
            .encode(source["content_preview"], normalize_embeddings=True)
            .tolist()
        )
        await insert_embedding(
            raw_event_id=source["external_id"],
            neo4j_node_id=f"source:{source['external_id']}",
            node_type="Source",
            content_text=source["content_preview"],
            embedding=v,
        )


async def _write_links(session: Any) -> None:
    """Write CAUSED, SUPERSEDES and EXPERTISE_IN links."""
    for statement, concept_name in _CAUSAL_LINKS:
        await session.run(_MERGE_CAUSED, statement=statement, concept_name=concept_name)
    logger.info("seed.causal_links_written", count=len(_CAUSAL_LINKS))
    for new_statement, old_statement in _SUPERSEDES_LINKS:
        await session.run(
            _MERGE_SUPERSEDES,
            new_statement=new_statement,
            old_statement=old_statement,
        )
    logger.info("seed.supersedes_links_written", count=len(_SUPERSEDES_LINKS))
    for (
        entity_name,
        concept_name,
        contribution_score,
        contribution_count,
        last_contribution_at,
    ) in _EXPERTISE_IN_EDGES:
        await session.run(
            _MERGE_EXPERTISE_IN,
            entity_name=entity_name,
            concept_name=concept_name,
            contribution_score=contribution_score,
            contribution_count=contribution_count,
            last_contribution_at=last_contribution_at.isoformat(),
        )
    logger.info("seed.expertise_edges_written", count=len(_EXPERTISE_IN_EDGES))
    for eid, cname in _MENTIONED_IN:
        await session.run(_MERGE_MENTIONED_IN, eid=eid, cname=cname, ma=_T1.isoformat())
    import hashlib

    for ct, desc, cns in _CONTRADICTIONS:
        key = hashlib.sha256(f"{ct}|{','.join(sorted(cns))}".encode()).hexdigest()[:32]
        await session.run(
            _MERGE_CONTRAD,
            key=key,
            ct=ct,
            desc=desc,
            da=_T3.isoformat(),
            cns=cns,
        )


async def run_seed(driver: AsyncDriver | None = None) -> None:
    """Apply schema then write the idempotent seed dataset."""
    driver = driver or get_driver()
    await apply_schema(driver)
    logger.info("seed.schema_applied")
    async with driver.session() as session:
        await _write_nodes(session)
        await _write_embeddings()
        await _write_links(session)
    try:
        from app.database.seeds.ktd_docs import seed_ktd_documents

        await seed_ktd_documents()
    except Exception:
        pass
    logger.info(
        "seed.complete",
        concepts=len(CONCEPTS),
        entities=len(ENTITIES),
        decisions=len(DECISIONS),
        sources=len(SOURCES),
        questions=len(QUESTIONS),
    )
