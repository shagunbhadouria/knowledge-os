"""Graph detail routes: relationships, node detail, history and drift."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.graph import repository, temporal_repository
from app.graph.node_detail import is_verified, recency_days
from app.retrieval.confidence_scorer import build_breakdown
from app.shared.constants import (
    RATE_LIMIT_GRAPH_DRIFT,
    RATE_LIMIT_GRAPH_NODE,
    RATE_LIMIT_GRAPH_READ,
)
from app.shared.errors import NotFoundError, ValidationError
from app.shared.limiter import limiter
from app.shared.schemas import (
    DriftResponse,
    Envelope,
    GraphHistoryResponse,
    GraphNode,
    NodeDetailResponse,
)
from app.shared.timestamps import utc_iso

router = APIRouter(tags=["graph"])
_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


@router.get("/graph/relationships", response_model=Envelope[dict[str, Any]])
@limiter.limit(RATE_LIMIT_GRAPH_READ)
async def list_relationships(
    request: Request,
    response: Response,
    claims: _Claims,
) -> Envelope[dict[str, Any]]:
    """All relationships in the graph, for drawing connections."""

    links = await repository.list_all_relationships()
    payload = {"links": links, "relationships": links}
    return Envelope.ok(payload, request_id=request.state.request_id)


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
    """Single node's properties, relationships, sources and confidence.

    The required `type` param is an intentional R-68 deviation; see this
    module's top docstring.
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
            "at": utc_iso(at),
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

    from app.intelligence.drift_detector import detect_drift as _detect_drift

    drift = await _detect_drift(concept, from_, to)

    data = DriftResponse(
        drift_detected=drift["drift_detected"],
        summary=drift["summary"],
        changes=drift["changes"],
    )
    return Envelope.ok(data, request_id=request.state.request_id)
