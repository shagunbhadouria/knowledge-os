"""FastAPI dependency enforcing JWT auth on protected routes.

Blueprint 2.4 API table: 10 of the 18 endpoints require Auth: JWT
(everything except /health, /auth/google, /auth/refresh,
/ingest/github/webhook, and /ingest/slack/webhook - the last two use
their own HMAC/signing-secret verification instead, see
app/ingestion/webhook_signatures.py). Phase 4 exit criterion:
"Invalid JWT returns 401 UNAUTHORIZED - never 500", "Expired JWT
returns 401 TOKEN_EXPIRED - never 500".

Applies uniformly to every route requiring JWT per the Blueprint
table, including routes still on their Phase 2 501 stub bodies - an
unauthenticated caller must be rejected before reaching "not
implemented yet" logic, not after. A prior session's own docstring in
app/graph/routes.py flagged this explicitly: "These routes are NOT
safe to expose publicly until Phase 4 lands."
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.jwt_service import AccessTokenClaims, decode_access_token
from app.shared.errors import UnauthorizedError

# auto_error=False, not the default True: HTTPBearer's own auto-error
# path raises a bare starlette HTTPException("Not authenticated"), not
# one of this project's OmniRAGError subclasses - it would return the
# standard error-handling middleware's generic HTTPException envelope
# instead of the UNAUTHORIZED code this project's own error taxonomy
# defines. Handling the missing-header case explicitly below keeps
# every failure path (missing header, malformed header, invalid
# token, expired token) going through the same OmniRAGError types the
# rest of the app already uses.
_bearer_scheme = HTTPBearer(auto_error=False)


async def require_auth(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
) -> AccessTokenClaims:
    """Dependency for protected routes: `claims: Annotated[AccessTokenClaims,
    Depends(require_auth)]` as a route parameter. Returns the decoded,
    verified claims (available to the route if it needs
    workspace_id/user_id/email) or raises UnauthorizedError /
    TokenExpiredError, both already mapped to the standard envelope by
    app/shared/middleware.py's existing OmniRAGError handler - no new
    error-handling wiring needed here.
    """

    if credentials is None:
        raise UnauthorizedError("Missing Authorization header.")

    return decode_access_token(credentials.credentials)
