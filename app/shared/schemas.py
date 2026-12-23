"""Shared Pydantic models and API schema contracts.

Rule R-33: every shape shared across more than one module lives here,
once. Nothing here contains business logic (Rule R-48 layer 5) — pure
data contracts only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal, TypeVar
from uuid import uuid4

from pydantic import AfterValidator, BaseModel, Field

from app.shared.constants import API_VERSION
from app.shared.errors import _validate_date_str

DataT = TypeVar("DataT")


class HealthResponse(BaseModel):
    """GET /health response — not wrapped in the standard envelope,
    since it must stay trivially parseable by uptime monitors and
    load balancers (Rule R-89: explicit per-service status, never a
    bare 200)."""

    status: Literal["healthy", "degraded", "starting", "disabled"]
    services: dict[str, Literal["healthy", "unhealthy", "starting", "disabled"]]
    memory_mb: float | None = None


class ErrorDetail(BaseModel):
    """The `error` object in the standard envelope. `fields` is only
    populated for VALIDATION_ERROR-style responses."""

    code: str
    message: str
    fields: list[dict[str, str]] | None = None


class Meta(BaseModel):
    """The `meta` object present on every response, success or error."""

    version: str = API_VERSION
    request_id: str = Field(default_factory=lambda: str(uuid4()))
    timestamp: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class Envelope[DataT](BaseModel):
    """Standard API response envelope (Blueprint 2.4, Rule R-28).

    Every endpoint returns exactly this shape:

        { "success": true,  "data": {...}, "error": null,  "meta": {...} }
        { "success": false, "data": null,  "error": {...}, "meta": {...} }

    Construct via Envelope.ok(...) or Envelope.fail(...) rather than
    the constructor directly, so success/data/error can never be set
    inconsistently with each other.
    """

    success: bool
    data: DataT | None = None
    error: ErrorDetail | None = None
    meta: Meta = Field(default_factory=Meta)

    @classmethod
    def ok(cls, data: DataT, *, request_id: str | None = None) -> Envelope[DataT]:
        meta = Meta(request_id=request_id) if request_id else Meta()
        return cls(success=True, data=data, error=None, meta=meta)

    @classmethod
    def fail(
        cls,
        code: str,
        message: str,
        *,
        fields: list[dict[str, str]] | None = None,
        request_id: str | None = None,
    ) -> Envelope[Any]:
        meta = Meta(request_id=request_id) if request_id else Meta()
        return cls(
            success=False,
            data=None,
            error=ErrorDetail(code=code, message=message, fields=fields),
            meta=meta,
        )


# ---------------------------------------------------------------------------
# Request / response shapes for the 18 locked endpoints (Blueprint 2.4).
# Phase 2 scope: shapes only, enforced at the boundary (Rule R-31) even
# though the handlers themselves still raise EndpointNotImplementedError.
# ---------------------------------------------------------------------------


class GoogleOAuthRequest(BaseModel):
    code: str = Field(min_length=1)
    state: str | None = None
    code_verifier: str | None = None


class TokenRefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class UserSummary(BaseModel):
    """Minimal user info returned alongside tokens - not the full
    users collection document, just what the frontend needs to render
    a signed-in state."""

    email: str
    name: str
    workspace_id: str


class TokenResponse(BaseModel):
    """Blueprint 2.4: POST /auth/google -> 200 { token, refresh_token,
    user }. Field is `token` not `access_token` to match the locked
    contract exactly."""

    token: str
    refresh_token: str
    user: UserSummary


class TokenRefreshResponse(BaseModel):
    """Blueprint 2.4: POST /auth/refresh -> 200 { token,
    refresh_token }. No user object - the client already has it from
    the initial /auth/google response."""

    token: str
    refresh_token: str


class QueryFilters(BaseModel):
    date_from: Annotated[str | None, AfterValidator(_validate_date_str)] = None
    date_to: Annotated[str | None, AfterValidator(_validate_date_str)] = None
    source_type: str | None = None


class QueryRequest(BaseModel):
    question: str = Field(min_length=1)
    filters: QueryFilters | None = None


class Citation(BaseModel):
    source_id: str
    url: str | None = None
    excerpt: str


class QueryResponse(BaseModel):
    answer: str
    citations: list[Citation]
    confidence: float | None
    confidence_breakdown: dict[str, Any] = {}
    query_type: str
    agents_used: list[str]
    support_ratio: float = 1.0
    answer_mode: str = "graph"
    web_sources: list[dict[str, str]] = []


class GraphNode(BaseModel):
    id: str
    type: str
    properties: dict[str, Any]


class GraphNodesResponse(BaseModel):
    nodes: list[GraphNode]
    total: int
    links: list[dict[str, Any]] = []
    relationships: list[dict[str, Any]] = []


class NodeDetailResponse(BaseModel):
    node: GraphNode
    relationships: list[dict[str, Any]]
    sources: list[str]
    confidence_breakdown: dict[str, Any]


class GraphHistoryResponse(BaseModel):
    node_state_at_timestamp: dict[str, Any] | None
    changes_since: list[dict[str, Any]]


class DriftChange(BaseModel):
    property: str
    old_value: str
    new_value: str
    changed_at: str


class DriftResponse(BaseModel):
    drift_detected: bool
    summary: str
    changes: list[dict[str, Any]]


class Expert(BaseModel):
    entity_id: str
    name: str
    contribution_score: float


class ExpertsResponse(BaseModel):
    experts: list[Expert]
    gap_risk: str


class QuestionOut(BaseModel):
    id: str
    text: str
    ask_count: int


class Gap(BaseModel):
    text: str
    asked_by: str
    asked_at: str
    ask_count: int


class KnowledgeGap(BaseModel):
    concept: str
    ask_count: int


class GapsResponse(BaseModel):
    gaps: list[Gap]
    unanswered_questions: list[QuestionOut]


class KtdTriggerResponse(BaseModel):
    generated_count: int


class GeneratedDocument(BaseModel):
    id: str
    doc_type: str
    trust_tier: str
    # Person the document is about. KTD rows store the canonical Entity name
    # here; older rows may not set it, so it stays optional.
    subject_entity_id: str | None = None
    approvals_received: int
    # Set only once a KTD is promoted at KTD_APPROVALS_REQUIRED approvals
    # (Blueprint 2.3's generated_documents.verified_at column).
    verified_at: str | None = None


class DocumentsResponse(BaseModel):
    documents: list[GeneratedDocument]


class DocumentApprovalResponse(BaseModel):
    document: GeneratedDocument
    approvals_received: int
    verified: bool


class DocumentApproval(BaseModel):
    user_id: str
    approver_name: str
    approved_at: str


class DocumentDetailResponse(BaseModel):
    document: GeneratedDocument
    content: str
    approvals_required: int
    approvals: list[DocumentApproval]


class WorkspaceStatusResponse(BaseModel):
    entity_count: int
    decision_count: int
    source_count: int
    gap_count: int
    last_ingested_at: str | None


class IngestAcceptedResponse(BaseModel):
    event_id: str
    queued: bool


class FileUploadAcceptedResponse(BaseModel):
    file_id: str
    status: str


class IngestStatusResponse(BaseModel):
    status: str
    neo4j_nodes_created: int
    error_message: str | None
