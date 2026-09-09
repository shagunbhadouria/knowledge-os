"""FastAPI routes for GitHub, Slack, and file ingestion.

Phase 2: stubs only. Real HMAC/signing-secret validation and Redis
Streams publishing land in Phase 5 (Blueprint 4.2).

Phase 4: slowapi rate limiting applied to all four routes. JWT auth
(require_auth) applied only to /files and /status/{event_id} - the
Blueprint 2.4 API table marks the two webhook routes Auth: "GitHub
HMAC" / "Slack signing secret" respectively, not JWT (GitHub and Slack
cannot send a bearer token; their own signature schemes are the auth
mechanism, wired in Phase 5 alongside the routes themselves per
app/ingestion/webhook_signatures.py's own scoping note).

CR-03 envelope retrofit (this session): /files and /status/{event_id}
now wrap their future success payload in Envelope[X] (user confirmed
Option B). The two webhook routes are deliberately left untouched -
they already have no response_model at all (GitHub/Slack define the
request shape, not us; the eventual 202 Accepted response is a small,
fixed shape that will get its own Envelope wrapping when Phase 5
implements the route body, not before).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.shared.constants import (
    RATE_LIMIT_INGEST_FILES,
    RATE_LIMIT_INGEST_STATUS,
    RATE_LIMIT_INGEST_WEBHOOK,
)
from app.shared.errors import EndpointNotImplementedError
from app.shared.limiter import limiter
from app.shared.schemas import (
    Envelope,
    FileUploadAcceptedResponse,
    IngestStatusResponse,
)

router = APIRouter(prefix="/api/v1/ingest", tags=["ingestion"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]


@router.post("/github/webhook")
@limiter.limit(RATE_LIMIT_INGEST_WEBHOOK)
async def github_webhook(request: Request, response: Response) -> None:
    """GitHub webhook receiver. Rate limit: 500/min. Implemented in
    Phase 5 with HMAC-SHA256 signature validation (Rule R-31).

    No Pydantic body model: GitHub defines this payload shape, not us
    — validating it as "ours" would mean silently rejecting valid
    GitHub payloads whenever their schema evolves. No require_auth -
    GitHub cannot send a bearer token; HMAC signature verification is
    this route's actual auth mechanism, wired in Phase 5.
    """

    raise EndpointNotImplementedError(
        "POST /ingest/github/webhook is not implemented yet."
    )


@router.post("/slack/webhook")
@limiter.limit(RATE_LIMIT_INGEST_WEBHOOK)
async def slack_webhook(request: Request, response: Response) -> None:
    """Slack Events API receiver. Rate limit: 500/min. Implemented in
    Phase 5 with Slack signing-secret validation. Same no-fixed-schema
    and no-require_auth reasoning as the GitHub webhook above."""

    raise EndpointNotImplementedError(
        "POST /ingest/slack/webhook is not implemented yet."
    )


@router.post("/files", response_model=Envelope[FileUploadAcceptedResponse])
@limiter.limit(RATE_LIMIT_INGEST_FILES)
async def upload_file(
    request: Request, response: Response, claims: _Claims
) -> Envelope[FileUploadAcceptedResponse]:
    """PDF/DOCX upload, max 10MB. Rate limit: 20/min. Implemented in
    Phase 5. Multipart file param wired once real handling lands —
    Phase 2 keeps the response contract only."""

    raise EndpointNotImplementedError("POST /ingest/files is not implemented yet.")


@router.get("/status/{event_id}", response_model=Envelope[IngestStatusResponse])
@limiter.limit(RATE_LIMIT_INGEST_STATUS)
async def ingestion_status(
    request: Request, response: Response, claims: _Claims, event_id: str
) -> Envelope[IngestStatusResponse]:
    """Check processing status of an ingested event. Rate limit:
    100/min. Implemented in Phase 5."""

    raise EndpointNotImplementedError(
        f"GET /ingest/status/{event_id} is not implemented yet."
    )
