"""Intelligence feature routes — expert routing, knowledge gaps,
generated documents, and community verification.

Phase 2: this module was the four-route stub home. As of Phase 9 all
four are implemented for real, so no handler lives here any more:

  GET  /experts/{concept}       -> app/graph/routes.py
  GET  /gaps                    -> app/graph/routes.py
  GET  /documents               -> app/intelligence/community_verification.py
  POST /documents/{id}/approve  -> app/intelligence/community_verification.py

Keeping the (now empty) router matters: app/main.py's include list should
not have to change every time a handler moves, and a genuinely new
intelligence endpoint still has an obvious home.
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(prefix="/api/v1", tags=["intelligence"])
