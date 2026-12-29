"""Knowledge Transfer Document generation.

Blueprint 8.2 / Phase 9: auto-generate KTDs for entities that have been
inactive too long. Triggers from the app lifespan as a background asyncio task.
Uses a deterministic template only (no LLM). Generation is template-only.

- Scans Entity nodes whose last_active_at < now - Settings.ktd_inactivity_days
- Skips entities that already have a KTD in generated_documents
- Calls the template function to produce the KTD content
- Saves to Mongo generated_documents (trust_tier ai_draft, approvals_required 2)
- Logs the Celery deviation: this runs as a pure asyncio background task,
  not as a Celery worker, keeping it simple and dependency-light.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import get_settings
from app.database.mongodb import get_generated_documents_collection
from app.intelligence.entity_activity import _time_key
from app.intelligence.entity_activity import (
    merge_entity_activity as _merge_entity_activity,
)
from app.shared.logger import get_logger

logger = get_logger(__name__)


async def _find_stale_entities(driver: Any) -> list[dict[str, Any]]:
    """Find Entity nodes that have been inactive too long.

    Returns a list of entity dicts with canonical_name, last_active_at,
    and contribution history (concepts, decisions).
    """
    from neo4j import AsyncDriver

    if not isinstance(driver, AsyncDriver):
        # Try to get a driver
        from app.database.neo4j import get_driver as _get_driver

        driver = _get_driver()

    cutoff = datetime.now(UTC) - timedelta(days=get_settings().ktd_inactivity_days)
    async with driver.session() as session:
        result = await session.run(
            "MATCH (e:Entity) "
            "RETURN e.canonical_name AS canonical_name, "
            "       e.last_active_at AS last_active_at"
        )
        records = await result.data()
        alias_result = await session.run(
            "MATCH (alias:Entity)-[:ALIAS_OF*1..5]->(root:Entity) "
            "WHERE NOT (root)-[:ALIAS_OF]->() "
            "RETURN alias.canonical_name AS alias, root.canonical_name AS root"
        )
        alias_rows = await alias_result.data()
    alias_map = {str(r["alias"]): str(r["root"]) for r in alias_rows}
    entities = []
    for r in _merge_entity_activity(records, alias_map):
        last_active_key = _time_key(r["last_active_at"])
        if last_active_key is None or last_active_key >= cutoff:
            continue
        entity_name = r["canonical_name"]
        concepts, decisions = await _fetch_contribution_history(driver, entity_name)
        entities.append(
            {
                "canonical_name": entity_name,
                "last_active_at": r["last_active_at"],
                "concepts": concepts,
                "decisions": decisions,
            }
        )
    entities.sort(key=lambda item: str(item["last_active_at"]))
    return entities


async def _fetch_contribution_history(
    driver: Any, entity_name: str
) -> tuple[list[str], list[str]]:
    """Fetch concepts and decisions contributed by an entity."""
    concepts: list[str] = []
    decisions: list[str] = []
    async with driver.session() as session:
        concept_result = await session.run(
            "MATCH (root:Entity {canonical_name: $name}) "
            "MATCH (e:Entity)-[:ALIAS_OF*0..5]->(root) "
            "MATCH (e)-[r:EXPERTISE_IN]->(c:Concept) "
            "RETURN c.name AS name, max(r.contribution_score) AS score "
            "ORDER BY score DESC",
            name=entity_name,
        )
        concept_rows = await concept_result.data()
        concepts = [row["name"] for row in concept_rows]

        decision_result = await session.run(
            "MATCH (root:Entity {canonical_name: $name}) "
            "MATCH (e:Entity)-[:ALIAS_OF*0..5]->(root) "
            "MATCH (e)-[:DECIDED]->(d:Decision) "
            "RETURN DISTINCT d.statement AS statement, d.decided_at AS decided_at "
            "ORDER BY decided_at DESC",
            name=entity_name,
        )
        decision_rows = await decision_result.data()
        decisions = [row["statement"] for row in decision_rows]

    return concepts, decisions


async def _save_ktd_to_mongodb(
    entity_name: str,
    content: str,
    subject_entity_id: str | None = None,
    trigger: str = "inactivity_monitor",
) -> str:
    """Save a generated KTD to MongoDB generated_documents collection.

    Returns the inserted document's _id as a string.
    """
    from datetime import datetime

    collection = get_generated_documents_collection()

    generated_at = datetime.now(UTC)

    doc_id = await collection.insert_one(
        {
            "doc_type": "knowledge_transfer",
            "subject_entity_id": subject_entity_id or entity_name,
            "content": content,
            "trust_tier": KTD_TRUST_TIER,
            "verification_requests": [],
            "approvals_required": KTD_APPROVALS_REQUIRED,
            "approvals_received": 0,
            "trigger": trigger,
            "generated_at": generated_at,
            "verified_at": None,
        }
    )

    return str(doc_id.inserted_id)


async def trigger_ktd_manual(driver: Any) -> int:
    """Run KTD generation once for stale entities.

    Returns the number of KTDs generated.
    """
    stale_entities = await _find_stale_entities(driver)

    generated_count = 0
    for entity in stale_entities:
        entity_name = entity["canonical_name"]
        last_active = entity["last_active_at"]

        collection = get_generated_documents_collection()
        existing = await collection.find_one(
            {
                "doc_type": "knowledge_transfer",
                "subject_entity_id": entity_name,
            }
        )

        if existing:
            continue

        content = await _generate_ktd_content(
            entity_name,
            last_active,
            concepts=entity.get("concepts", []),
            decisions=entity.get("decisions", []),
        )

        await _save_ktd_to_mongodb(
            entity_name=entity_name,
            content=content,
            trigger="manual_trigger",
        )
        generated_count += 1

    return generated_count


async def _process_stale_entity(entity: dict[str, Any], driver: Any) -> None:
    """Generate a KTD for one stale entity if one does not already exist."""
    entity_name = entity["canonical_name"]
    last_active = entity["last_active_at"]

    # Check if a KTD already exists for this entity
    from app.database.mongodb import get_generated_documents_collection

    collection = get_generated_documents_collection()
    existing = await collection.find_one(
        {
            "doc_type": "knowledge_transfer",
            "subject_entity_id": entity_name,
        }
    )

    if existing:
        # Already has a KTD in ai_draft status; skip
        logger.info(
            "KTD already exists for entity",
            entity=entity_name,
            existing_ktd_id=str(existing.get("_id")),
        )
        return

    # Generate KTD content using deterministic template
    content = await _generate_ktd_content(
        entity_name,
        last_active,
        concepts=entity.get("concepts", []),
        decisions=entity.get("decisions", []),
    )

    # Save to MongoDB
    doc_id = await _save_ktd_to_mongodb(
        entity_name=entity_name,
        content=content,
        subject_entity_id=entity_name,
        trigger="inactivity_monitor",
    )

    logger.info(
        "KTD generated entity",
        entity=entity_name,
        doc_id=doc_id,
        trust_tier=KTD_TRUST_TIER,
        approvals_required=KTD_APPROVALS_REQUIRED,
    )


async def ktd_monitor_loop(driver: Any) -> None:
    """Background loop that scans for stale entities and generates KTDs.

    Runs indefinitely, checking every KTD_CHECK_INTERVAL_SECONDS.
    This is started as part of the app lifespan background tasks.
    """
    from app.shared.constants import KTD_CHECK_INTERVAL_SECONDS  # noqa: E402

    logger.info("KTD monitor loop started", interval_seconds=KTD_CHECK_INTERVAL_SECONDS)

    while True:
        try:
            # Find stale entities
            stale_entities = await _find_stale_entities(driver)

            for entity in stale_entities:
                await _process_stale_entity(entity, driver)

        except Exception as exc:
            logger.error(
                "KTD monitor loop error",
                error=str(exc),
                exc_info=True,
            )

        # Wait before next check
        await asyncio.sleep(KTD_CHECK_INTERVAL_SECONDS)


#: How often the KTD monitor checks for stale entities (in seconds)
KTD_CHECK_INTERVAL_SECONDS: int = 3600  # every hour

from app.intelligence.ktd_template import (  # noqa: E402
    KTD_APPROVALS_REQUIRED as KTD_APPROVALS_REQUIRED,
)
from app.intelligence.ktd_template import (  # noqa: E402
    KTD_TEMPLATE as KTD_TEMPLATE,
)
from app.intelligence.ktd_template import (  # noqa: E402
    KTD_TEMPLATE_VARS as KTD_TEMPLATE_VARS,
)
from app.intelligence.ktd_template import (  # noqa: E402
    KTD_TRUST_TIER as KTD_TRUST_TIER,
)
from app.intelligence.ktd_template import (  # noqa: E402
    _generate_ktd_content as _generate_ktd_content,
)
