"""slowapi Limiter singleton (Blueprint 2.4/Phase 4: rate limiting on
every public endpoint per its documented limit).

One Limiter instance, imported everywhere a `@limiter.limit(...)`
decorator is needed (app/auth/routes.py first; ingestion/query/graph
routes adopt the same pattern as their own rate limits are wired).
Registered on the FastAPI app exactly once, in app/main.py.
"""

from __future__ import annotations

from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address, headers_enabled=True)
