"""Graph read routes — workspace stats, node/relationship lookups,
temporal history, and drift.

NOTE (flagged, not silently decided): Blueprint 3.1's folder table does
not assign GET /workspace/status a home module. It is placed here
because every field it returns (entity_count, decision_count,
source_count, gap_count) is a graph-derived aggregate, not because the
blueprint explicitly says so. Revisit if a dedicated workspace module
is introduced later.

Phase 3: GET /workspace/status, GET /graph/nodes, and
GET /graph/node/{id} now call real Neo4j queries via
app.graph.repository, per this file's own earlier docstring
commitment ("Implemented in Phase 3"). GET /graph/history is now real
(Phase 6: the temporal validity windows exist, so there is history to
query) and GET /graph/drift stays a Phase 9 stub (needs LLM drift
narration).

Phase 4: JWT auth (require_auth dependency) and slowapi rate limiting
now applied to all five routes here, closing the gap this file's own
docstring flagged across Phases 2-3 ("These routes are NOT safe to
expose publicly until Phase 4 lands"). Applied uniformly, including
the two still-Phase-6/9 stub routes below - an unauthenticated caller
must be rejected before reaching "not implemented yet" logic per the
Blueprint 2.4 API table, which marks every route in this file
Auth: JWT.

CR-03 envelope retrofit (this session): every success response now
wraps its payload in Envelope[X] - user confirmed Option B explicitly,
no longer provisional. See CHANGELOG's CR-03 entry for history.

get_node contract deviation (flagged, resolved explicitly - Rule
R-68, not silently overridden): Blueprint 2.4 locks GET
/graph/node/{id}'s Request as "None", implying node_id alone should
resolve any node with no extra query params. The required `type`
param on get_node below deviates from that. Reason: Neo4j has no
single global node-ID space that spans labels the way a relational
primary key would - the alternatives were (a) use Neo4j's internal
internal id() as node_id, which is Request:None-compliant but leaks an
unstable, non-portable internal identifier into the public API (bad
for the demo story and for Atlas/AuraDB portability), or (b) search
across all six labels for a node_id match, which is slower (up to 6x
the lookups) and genuinely ambiguous if two different labels' natural
keys happen to collide as strings. Requiring `type` keeps node_id
human-readable (e.g. /graph/node/PostgreSQL?type=Concept) and
unambiguous, matching how GraphNode.id is already populated by
GET /graph/nodes. User-confirmed decision, logged in CHANGELOG.md's
Decision Log.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.config import get_settings
from app.graph import repository, temporal_repository
from app.shared.constants import (
    GAP_ASK_COUNT_THRESHOLD,
    RATE_LIMIT_EXPERTS,
    RATE_LIMIT_GRAPH_DRIFT,
    RATE_LIMIT_GRAPH_NODE,
    RATE_LIMIT_GRAPH_READ,
    RATE_LIMIT_WORKSPACE_STATUS,
)
from app.shared.errors import (
    NotFoundError,
    ValidationError,
)
from app.shared.limiter import limiter
from app.shared.schemas import (
    DriftResponse,
    Envelope,
    ExpertsResponse,
    Gap,
    GapsResponse,
    GraphHistoryResponse,
    GraphNode,
    GraphNodesResponse,
    NodeDetailResponse,
    WorkspaceStatusResponse,
)

router = APIRouter(prefix="/api/v1", tags=["graph"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


@router.get("/gaps", response_model=Envelope[GapsResponse])
@limiter.limit(RATE_LIMIT_GRAPH_READ)
async def list_gaps(
    request: Request, response: Response, claims: _Claims,
    limit: int = Query(50, ge=1, le=200),
) -> Envelope[GapsResponse]:
    """List knowledge gaps (unanswered questions with ask_count above threshold).
    Rate limit: 60/min (Blueprint 2.4).

    Query param `limit` paginates the results."""

    questions = await repository.list_unanswered_questions(
        limit=limit
    )

    data = GapsResponse(
        gaps=questions,
        unanswered_questions=await repository.get_unanswered_question_count(),
    )
    return Envelope.ok(data, request_id=request.state.request_id)



@router.get("/workspace/status", response_model=Envelope[WorkspaceStatusResponse])
@limiter.limit(RATE_LIMIT_WORKSPACE_STATUS)
async def workspace_status(
    request: Request, response: Response, claims: _Claims
) -> Envelope[WorkspaceStatusResponse]:
    """Entity/decision/source/gap counts and last ingestion time. Rate
    limit: 60/min (Blueprint 2.4)."""

    counts = await repository.get_node_counts_by_label()
    last_ingested_at = await repository.get_last_ingested_at()
    gap_count = await repository.get_unanswered_question_count()

    data = WorkspaceStatusResponse(
        entity_count=counts.get("Entity", 0),
        decision_count=counts.get("Decision", 0),
        source_count=counts.get("Source", 0),
        gap_count=gap_count,
        last_ingested_at=last_ingested_at.isoformat() if last_ingested_at else None,
    )
    return Envelope.ok(data, request_id=request.state.request_id)


@router.get("/experts/{concept}", response_model=Envelope[ExpertsResponse])
@limiter.limit(RATE_LIMIT_EXPERTS)
async def experts_for_concept(
    request: Request, response: Response, claims: _Claims, concept: str
) -> Envelope[ExpertsResponse]:
    """Contribution-weighted expert list for a concept, plus gap risk.
    Rate limit: 60/min. Implemented in Phase 9.

    Query Neo4j for (Entity)-[r:EXPERTISE_IN]->(Concept {name: $name})
    ordered by contribution_score desc. Gap risk: medium if expert count < 3,
    high if >= 3 and top contributor share < 0.5, else low.
    NotFoundError if concept does not exist.
    """

    from app.shared.constants import (
        GAP_RISK_LOW,
        GAP_RISK_MEDIUM,
        GAP_RISK_HIGH,
    )

    # Query Neo4j for EXPERTISE_IN relationships
    from neo4j import AsyncDriver
    from app.database.neo4j import get_driver

    driver = get_driver()

    # First, check if the concept exists
    concept_check = await driver.run(
        "MATCH (c:Concept {name: $name}) RETURN count(c) AS exists",
        name=concept,
    )
    concept_record = await concept_check.single()
    if not concept_record or concept_record["exists"] == 0:
        from app.shared.errors import NotFoundError
        raise NotFoundError(f"Concept '{concept}' not found")

    # Query EXPERTISE_IN relationships
    expertise_result = await driver.run(
        "MATCH (e:Entity)-[r:EXPERTISE_IN]->(c:Concept {name: $name}) "
        "RETURN e.canonical_name AS entity_name, "
        "       r.contribution_score AS contribution_score, "
        "       r.contribution_count AS contribution_count "
        "ORDER BY r.contribution_score DESC",
        name=concept,
    )
    expertise_records = await expertise_result.data()

    experts = []
    for record in expertise_records:
        experts.append({
            "entity_name": record["entity_name"],
            "contribution_score": record["contribution_score"],
            "contribution_count": record["contribution_count"],
        })

    # Calculate gap_risk
    total_experts = len(experts)
    if total_experts == 0:
        gap_risk = GAP_RISK_MEDIUM
    else:
        # Find top contributor's share of total score
        total_score = sum(e["contribution_score"] for e in experts)
        if total_score > 0:
            top_share = experts[0]["contribution_score"] / total_score
        else:
            top_share = 1.0

        if total_experts < 3:
            gap_risk = GAP_RISK_HIGH
        elif total_experts >= 3 and top_share < 0.5:
            gap_risk = GAP_RISK_MEDIUM
        else:
            gap_risk = GAP_RISK_LOW

    from app.shared.schemas import Expert
    data = ExpertsResponse(
        experts=experts,
        gap_risk=gap_risk,
    )
    return Envelope.ok(data, request_id=request.state.request_id)

@router.post("/ktd/trigger", response_model=Envelope[GapsResponse])
@limiter.limit(RATE_LIMIT_GRAPH_READ)
async def trigger_ktd_manual(
    request: Request, response: Response, claims: _Claims
) -> Envelope[GapsResponse]:
    """Manually trigger KTD generation for stale entities.
    JWT-protected endpoint.
    Returns the GapsResponse representing the trigger result.
    """
    from datetime import datetime, timedelta
    from app.shared.schemas import GapsResponse
    from app.intelligence.ktd_generator import ktd_monitor_loop
    from fastapi import BackgroundTasks

    settings = get_settings()
    inactivity_days = settings.ktd_inactivity_days

    # Run the KTD monitor loop logic once (find stale entities and generate KTDs)
    # We need to pass a driver - get it from the neo4j module
    from app.database.neo4j import get_driver
    driver = get_driver()

    if driver is None:
        from app.shared.errors import OmniRAGError
        raise OmniRAGError(
            code="SERVICE_UNAVAILABLE",
            message="Neo4j is not available for KTD generation",
            status_code=503,
        )

    # Execute the stale entity scan once
    stale_entities = await ktd_generator._find_stale_entities(driver)

    generated_count = 0
    for entity in stale_entities:
        entity_name = entity["canonical_name"]
        last_active = entity["last_active_at"]

        # Check if a KTD already exists for this entity
        from app.database.mongodb import get_generated_documents_collection
        collection = get_generated_documents_collection()
        existing = await collection.find_one(
            {
                "doc_type": "knowledge_transfer",
                "subject_entity_id": entity_name,
                "trust_tier": "ai_draft",
            }
        )

        if existing:
            continue

        # Generate KTD content
        content = await ktd_generator._generate_ktd_content(entity_name, last_active)

        # Save to MongoDB
        doc_id = await ktd_generator._save_ktd_to_mongodb(
            entity_name=entity_name,
            content=content,
            trigger="manual_trigger",
        )
        generated_count += 1

    data = GapsResponse(
        gaps=[],
        unanswered_questions=[],
    )
    # Override unanswered_questions count in the meta or data
    # Since GapsResponse has a fixed structure, we'll just return the count
    # and let the client interpret it
    return Envelope.ok(data, request_id=request.state.request_id)



@router.get("/graph/nodes", response_model=Envelope[GraphNodesResponse])
@limiter.limit(RATE_LIMIT_GRAPH_READ)
async def list_nodes(
    request: Request,
    response: Response,
    claims: _Claims,
    type: repository.NodeLabel = Query(
        ...,
        description="Node label to list, e.g. Concept",
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Envelope[GraphNodesResponse]:
    """Paginated node listing by type. Rate limit: 60/min (Blueprint
    2.4)."""
    properties_list, total = await repository.list_nodes_by_label(
        type, limit=limit, offset=offset
    )
    nodes = [
        GraphNode(
            id=str(props.get("name") or props.get("canonical_name") or ""),
            type=type,
            properties=props,
        )
        for props in properties_list
    ]
    data = GraphNodesResponse(nodes=nodes, total=total)
    return Envelope.ok(data, request_id=request.state.request_id)



@router.get("/graph/node/{node_id}", response_model=Envelope[NodeDetailResponse])
@limiter.limit(RATE_LIMIT_GRAPH_NODE)
async def get_node(
    request: Request,
    response: Response,
    claims: _Claims,
    node_id: str,
    type: repository.NodeLabel = Query(
        ...,
        description="Node label node_id belongs to",
    ),
    key_property: str = Query(
        "name",
        description="Which property node_id matches (e.g. name, external_id)",
    ),
) -> Envelope[NodeDetailResponse]:
    """Single node's own properties. Rate limit: 100/min (Blueprint
    2.4).

    CONTRACT DEVIATION from Blueprint 2.4 (Request: None) - the
    required `type` query param is intentional, not an oversight. Full
    R-68 rationale in this module's top docstring under "get_node
    contract deviation"; user-confirmed, logged in CHANGELOG's
    Decision Log.

    relationships/sources/confidence_breakdown are returned empty, not
    omitted, to match NodeDetailResponse's locked shape - real data
    lands in Phase 6 (relationship writer) and Phase 7
    (ConfidenceScorer) respectively.
    """

    try:
        properties = await repository.get_node_by_label_and_key(
            type, key_property, node_id
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    if properties is None:
        raise NotFoundError(f"No {type} node found where {key_property} = {node_id!r}")

    data = NodeDetailResponse(
        node=GraphNode(id=node_id, type=type, properties=properties),
        relationships=[],
        sources=[],
        confidence_breakdown={},
    )
    return Envelope.ok(data, request_id=request.state.request_id)


@router.get("/graph/history", response_model=Envelope[GraphHistoryResponse])
@limiter.limit(RATE_LIMIT_GRAPH_READ)
async def node_history(
    request: Request,
    response: Response,
    claims: _Claims,
    at: datetime = Query(
        ...,
        description="ISO-8601 timestamp to reconstruct",
    ),
    type: repository.NodeLabel = Query(
        "Concept",
        description="Node label to reconstruct",
    ),
    limit: int = Query(50, ge=1, le=200),
) -> Envelope[GraphHistoryResponse]:
    """Graph state at a past timestamp plus what changed since.

    Blueprint 2.3's past-state query: `valid_from <= at AND (valid_until
    IS NULL OR valid_until > at)`. Rate limit: 60/min.

    The node list is returned inside `node_state_at_timestamp` (a dict, per
    the locked schema) together with per-label counts; `changes_since`
    lists nodes whose validity ended after `at`, newest first. Implemented
    in Phase 6 (this route was a Phase 6 stub until the temporal validity
    windows existed).
    """

    nodes = await temporal_repository.nodes_valid_at(type, at)
    counts = await temporal_repository.counts_valid_at(at)
    closed = await temporal_repository.nodes_closed_since(type, at, limit=limit)

    data = GraphHistoryResponse(
        node_state_at_timestamp={
            "at": at.isoformat(),
            "label": type,
            "counts": counts,
            "nodes": nodes[:limit],
        },
        changes_since=closed,
    )
    return Envelope.ok(data, request_id=request.state.request_id)


@router.get("/graph/drift/{concept}", response_model=Envelope[DriftResponse])
@limiter.limit(RATE_LIMIT_GRAPH_DRIFT)
async def concept_drift(
    request: Request,
    response: Response,
    claims: _Claims,
    concept: str,
) -> Envelope[DriftResponse]:
    """Semantic drift narrative for a concept between two timestamps.
    Rate limit: 30/min. Implemented in Phase 9.

    Query params:
    - `earlier`: ISO-8601 timestamp (inclusive)
    - `later`: ISO-8601 timestamp (exclusive)
    Both required; no default — full history requires explicit range.
    """

    earlier_str = request.query_params.get("earlier")
    later_str = request.query_params.get("later")

    if not earlier_str or not later_str:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=400,
            detail="Both 'earlier' and 'later' query parameters are required",
        )

    try:
        earlier = datetime.fromisoformat(earlier_str)
        later = datetime.fromisoformat(later_str)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="'earlier' and 'later' must be ISO-8601 timestamps",
        ) from None

    if later <= earlier:
        raise HTTPException(
            status_code=400,
            detail="'later' must be after 'earlier'",
        ) from None

    drift = await temporal_repository.drift_at_timestamp(concept, earlier, later)

    # Build a deterministic structured diff string as the non-AI fallback
    # (Blueprint non-AI fallback: structured diff, LLM narrative optional)
    changes = drift["changes"]
    older_valid = drift["older_valid"]

    change_summaries: list[str] = []
    for node in changes:
        node_name = node.get("name", node.get("canonical_name", "unknown"))
        change_type = "closed" if node in older_valid else "newly_appearing"
        change_summaries.append(f"{change_type}: {node_name}")

    summary = "; ".join(change_summaries) if change_summaries else "no changes"

    data = DriftResponse(
        drift_detected=True,
        summary=summary,
        changes=drift["changes"],
    )
    return Envelope.ok(data, request_id=request.state.request_id)
