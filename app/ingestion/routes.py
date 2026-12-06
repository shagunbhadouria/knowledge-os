"""FastAPI routes for GitHub, Slack and file ingestion (Phase 5).

Routes only authenticate the caller and hand off (Rule R-31, under 100
lines): webhooks are authenticated by their own HMAC / signing-secret
scheme (GitHub and Slack cannot send a bearer token), the file and
status routes by JWT. No Pydantic body model on the webhooks - GitHub
and Slack define those shapes, not us. Signature checks run on the raw
body bytes BEFORE any parsing, including Slack's URL-verification
challenge, which Slack also signs.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from fastapi.responses import JSONResponse

from app.auth.dependencies import require_auth
from app.auth.jwt_service import AccessTokenClaims
from app.ingestion.handlers import (
    get_ingest_status,
    handle_file_upload,
    handle_github_delivery,
    handle_slack_callback,
    parse_slack_body,
)
from app.ingestion.webhook_signatures import (
    verify_github_signature,
    verify_slack_signature,
)
from app.shared.constants import (
    BYTES_PER_MB,
    MAX_UPLOAD_FILE_SIZE_MB,
    RATE_LIMIT_INGEST_FILES,
    RATE_LIMIT_INGEST_STATUS,
    RATE_LIMIT_INGEST_WEBHOOK,
)
from app.shared.errors import InvalidSignatureError
from app.shared.limiter import limiter
from app.shared.schemas import (
    Envelope,
    FileUploadAcceptedResponse,
    IngestAcceptedResponse,
    IngestStatusResponse,
)

router = APIRouter(prefix="/api/v1/ingest", tags=["ingestion"])

_Claims = Annotated[AccessTokenClaims, Depends(require_auth)]
_HTTP_ACCEPTED = 202


@router.post("/github/webhook", status_code=_HTTP_ACCEPTED)
@limiter.limit(RATE_LIMIT_INGEST_WEBHOOK)
async def github_webhook(
    request: Request, response: Response
) -> Envelope[IngestAcceptedResponse]:
    """GitHub receiver. 202 {event_id, queued}; 401 INVALID_SIGNATURE."""

    body = await request.body()
    if not verify_github_signature(body, request.headers.get("X-Hub-Signature-256")):
        raise InvalidSignatureError("Invalid GitHub webhook signature.")
    accepted = await handle_github_delivery(
        body,
        event_type=request.headers.get("X-GitHub-Event", ""),
        delivery_id=request.headers.get("X-GitHub-Delivery", ""),
    )
    return Envelope.ok(accepted)


@router.post("/slack/webhook")
@limiter.limit(RATE_LIMIT_INGEST_WEBHOOK)
async def slack_webhook(request: Request, response: Response) -> JSONResponse:
    """Slack receiver. 200 bare {challenge} for URL verification (Slack
    requires the top-level key, so no envelope); 202 envelope for
    events; 401 INVALID_SIGNATURE."""

    body = await request.body()
    if not verify_slack_signature(
        body,
        request.headers.get("X-Slack-Signature"),
        request.headers.get("X-Slack-Request-Timestamp"),
    ):
        raise InvalidSignatureError("Invalid Slack request signature.")
    payload = parse_slack_body(body)
    if payload.get("type") == "url_verification":
        return JSONResponse({"challenge": payload.get("challenge", "")})
    accepted = await handle_slack_callback(payload)
    return JSONResponse(
        Envelope.ok(accepted).model_dump(mode="json"), status_code=_HTTP_ACCEPTED
    )


@router.post(
    "/files",
    response_model=Envelope[FileUploadAcceptedResponse],
    status_code=_HTTP_ACCEPTED,
)
@limiter.limit(RATE_LIMIT_INGEST_FILES)
async def upload_file(
    request: Request,
    response: Response,
    claims: _Claims,
    file: Annotated[UploadFile, File()],
) -> Envelope[FileUploadAcceptedResponse]:
    """PDF/DOCX upload, max 10MB. Reads at most limit+1 bytes so an
    oversized upload is rejected (413) without buffering all of it."""

    content = await file.read(MAX_UPLOAD_FILE_SIZE_MB * BYTES_PER_MB + 1)
    accepted = await handle_file_upload(
        file.filename or "", content, uploader=claims.email
    )
    return Envelope.ok(accepted)


@router.get("/status/{event_id}", response_model=Envelope[IngestStatusResponse])
@limiter.limit(RATE_LIMIT_INGEST_STATUS)
async def ingestion_status(
    request: Request, response: Response, claims: _Claims, event_id: str
) -> Envelope[IngestStatusResponse]:
    """Processing status of one event or one uploaded file."""

    return Envelope.ok(await get_ingest_status(event_id))
