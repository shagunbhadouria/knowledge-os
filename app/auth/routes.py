"""Auth routes — Google OAuth exchange and JWT refresh.

Phase 4: real implementation. Route handlers validate input (already
done at the boundary via Pydantic per Rule R-31) and delegate to
app/auth/service.py and app/auth/jwt_service.py - no business logic,
no direct Redis/MongoDB/Authlib calls here (Rule R-48 layer 1).

CR-03 envelope retrofit (this session): every success response now
wraps its payload in Envelope[X] (success/data/error/meta), matching
Blueprint 2.4's general envelope rule. Previously these routes
returned the bare Pydantic model directly, matching the Blueprint's
own per-endpoint response tables instead - see CHANGELOG's CR-03
entry for the full conflict history. User confirmed Option B
(wrap everything) explicitly; this is no longer provisional.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.auth.jwt_service import revoke_refresh_token, rotate_refresh_token
from app.auth.service import exchange_google_code
from app.shared.constants import RATE_LIMIT_AUTH_GOOGLE, RATE_LIMIT_AUTH_REFRESH
from app.shared.limiter import limiter
from app.shared.schemas import (
    Envelope,
    GoogleOAuthRequest,
    TokenRefreshRequest,
    TokenRefreshResponse,
    TokenResponse,
    UserSummary,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/google", response_model=Envelope[TokenResponse])
@limiter.limit(RATE_LIMIT_AUTH_GOOGLE)
async def google_oauth_exchange(
    request: Request, response: Response, body: GoogleOAuthRequest
) -> Envelope[TokenResponse]:
    """Exchange a Google OAuth code for an OmniRAG session.

    request: Request is required by slowapi's @limiter.limit decorator
    (reads the client IP for the rate-limit bucket key). response:
    Response is also required by slowapi with headers_enabled=True -
    when a route returns a Pydantic model (not a raw
    starlette.responses.Response), slowapi's async_wrapper injects
    X-RateLimit-* headers onto this injected `response` object instead
    (confirmed by reading slowapi.extension's async_wrapper source:
    `kwargs.get("response")` is exactly the FastAPI dependency-
    injection convention it relies on). Omitting this parameter causes
    a 500 on every successful (non-429) response once headers_enabled
    is True - caught via test, not visible from reading the decorator
    usage alone. Rate limit: 20/min (Blueprint 2.4).
    """

    tokens = await exchange_google_code(
        body.code, state=body.state, code_verifier=body.code_verifier
    )
    data = TokenResponse(
        token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        user=UserSummary(
            email=tokens.email, name=tokens.name, workspace_id=tokens.workspace_id
        ),
    )
    return Envelope.ok(data, request_id=request.state.request_id)


@router.post("/refresh", response_model=Envelope[TokenRefreshResponse])
@limiter.limit(RATE_LIMIT_AUTH_REFRESH)
async def refresh_token(
    request: Request, response: Response, body: TokenRefreshRequest
) -> Envelope[TokenRefreshResponse]:
    """Exchange a refresh token for a new access + refresh pair
    (rotation, Rule R-53). response: Response required - see
    google_oauth_exchange docstring above. Rate limit: 30/min
    (Blueprint 2.4)."""

    tokens = await rotate_refresh_token(body.refresh_token)
    data = TokenRefreshResponse(
        token=tokens.access_token, refresh_token=tokens.refresh_token
    )
    return Envelope.ok(data, request_id=request.state.request_id)


@router.post("/logout", response_model=Envelope[dict[str, str]])
@limiter.limit(RATE_LIMIT_AUTH_REFRESH)
async def logout(
    request: Request, response: Response, body: TokenRefreshRequest
) -> Envelope[dict[str, str]]:
    """Revoke a refresh token (logout). Idempotent."""
    await revoke_refresh_token(body.refresh_token)
    return Envelope.ok({}, request_id=request.state.request_id)
