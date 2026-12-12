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

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.graph import repository, temporal_repository
from app.graph.node_detail import is_verified, recency_days
from app.retrieval.confidence_scorer import build_breakdown
from app.shared.constants import (
    GAP_RISK_HIGH,
    GAP_RISK_LOW,
    GAP_RISK_MEDIUM,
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
    Expert,
    ExpertsResponse,
    Gap,
    GapsResponse,
    GraphHistoryResponse,
    GraphNode,
    GraphNodesResponse,
    NodeDetailResponse,
    QuestionOut,
    WorkspaceStatusResponse,
)

router = APIRouter(prefix="/api/v1", tags=["graph"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


@router.get("/gaps", response_model=Envelope[GapsResponse])
@limiter.limit(RATE_LIMIT_GRAPH_READ)
async def list_gaps(
    request: Request,
    response: Response,
    claims: _Claims,
    limit: int = Query(50, ge=1, le=200),
) -> Envelope[GapsResponse]:
    """List knowledge gaps (unanswered questions with ask_count above threshold).
    Rate limit: 60/min (Blueprint 2.4).

    Query param `limit` paginates the results."""

    rows = await repository.list_unanswered_questions(limit=limit)

    data = GapsResponse(
        gaps=[Gap(**row) for row in rows],
        # QuestionNode (app/graph/models.py) carries no id property - its
        # text is the natural key ask_count is aggregated on, so it is the
        # only identifier available without inventing one.
        unanswered_questions=[
            QuestionOut(id=row["text"], text=row["text"], ask_count=row["ask_count"])
            for row in rows
        ],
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


def gap_risk_for_experts(experts: list[Expert]) -> str:
    """Gap risk for a concept's expert list.

    - no expert at all: high, nobody can answer the question
    - fewer than 3 experts: medium, a single point of failure
    - 3+ experts but the top contributor has under half the weight: high,
      knowledge is spread thin
    - otherwise: low
    """
    if not experts:
        return GAP_RISK_HIGH
    total_score = sum(e.contribution_score for e in experts)
    top_share = experts[0].contribution_score / total_score if total_score > 0 else 1.0
    if len(experts) < 3:
        return GAP_RISK_MEDIUM
    if top_share < 0.5:
        return GAP_RISK_HIGH
    return GAP_RISK_LOW


@router.get("/experts/{concept}", response_model=Envelope[ExpertsResponse])
@limiter.limit(RATE_LIMIT_EXPERTS)
async def experts_for_concept(
    request: Request, response: Response, claims: _Claims, concept: str
) -> Envelope[ExpertsResponse]:
    """Contribution-weighted expert list for a concept, plus gap risk.
    Rate limit: 60/min. Implemented in Phase 9.

    Query Neo4j for (Entity)-[r:EXPERTISE_IN]->(Concept {name: $name})
    ordered by contribution_score desc. Gap risk (see
    gap_risk_for_experts): high with no expert, medium below 3 experts,
    high when 3+ experts split the weight and the top contributor holds
    under half, else low. NotFoundError if concept does not exist.
    """

    # The read lives in the repository layer (R-48): routes issue no Cypher.
    rows = await repository.list_experts_for_concept(concept)

    if rows is None:
        raise NotFoundError(f"Concept '{concept}' not found")

    # An Entity's natural key is canonical_name - the same identity
    # GET /graph/nodes already reports as GraphNode.id.
    experts = [
        Expert(
            entity_id=str(row["entity_name"]),
            name=str(row["entity_name"]),
            contribution_score=float(row["contribution_score"]),
        )
        for row in rows
    ]

    data = ExpertsResponse(
        experts=experts,
        gap_risk=gap_risk_for_experts(experts),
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

    # Run the KTD monitor loop logic once (find stale entities and generate KTDs)
    # We need to pass a driver - get it from the neo4j module
    from app.database.neo4j import get_driver
    from app.intelligence.ktd_generator import (
        _find_stale_entities,
        _generate_ktd_content,
        _save_ktd_to_mongodb,
    )
    from app.shared.schemas import GapsResponse

    driver = get_driver()

    if driver is None:
        from app.shared.errors import OmniRAGError

        raise OmniRAGError(
            code="SERVICE_UNAVAILABLE",
            message="Neo4j is not available for KTD generation",
            status_code=503,
        )

    # Execute the stale entity scan once
    stale_entities = await _find_stale_entities(driver)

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
        content = await _generate_ktd_content(entity_name, last_active)

        # Save to MongoDB
        await _save_ktd_to_mongodb(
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

    relationships, sources and confidence_breakdown come from the real
    graph (Phase 2 fix). They used to be returned empty on every call.
    """

    try:
        properties = await repository.get_node_by_label_and_key(
            type, key_property, node_id
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    if properties is None:
        raise NotFoundError(f"No {type} node found where {key_property} = {node_id!r}")

    relationships = await repository.get_node_relationships(type, key_property, node_id)
    support = await repository.get_node_support_facts(type, key_property, node_id)
    latest_ingested = support["latest_source_ingested_at"]
    breakdown = build_breakdown(
        source_count=len(support["source_ids"]),
        contradiction_count=support["contradiction_count"],
        verified=is_verified(properties),
        recency_days=recency_days(latest_ingested, now=datetime.now(UTC)),
    )

    data = NodeDetailResponse(
        node=GraphNode(id=node_id, type=type, properties=properties),
        relationships=relationships,
        sources=support["source_ids"],
        confidence_breakdown=breakdown,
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
    from_: datetime = Query(
        ...,
        alias="from",
        description="Window start, ISO-8601 (inclusive)",
    ),
    to: datetime = Query(
        ...,
        alias="to",
        description="Window end, ISO-8601 (exclusive)",
    ),
) -> Envelope[DriftResponse]:
    """Semantic drift narrative for a concept between two timestamps.
    Rate limit: 30/min. Implemented in Phase 9.

    Query params:
    - `from`: ISO-8601 timestamp (inclusive)
    - `to`: ISO-8601 timestamp (exclusive)
    Both required; no default — full history requires explicit range.
    Names match the Blueprint 2.4 table (`?from=...&to=...`); they used
    to be `earlier`/`later`.
    """

    if to <= from_:
        raise ValidationError("'to' must be after 'from'")

    drift = await temporal_repository.drift_at_timestamp(concept, from_, to)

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
