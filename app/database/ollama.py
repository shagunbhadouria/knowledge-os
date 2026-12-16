"""Ollama connectivity check for the health endpoint.

Ollama has no client library usage in the health path; this module probes
the configured server's /api/tags endpoint. Never raises; returns a bool.
"""

from __future__ import annotations

import httpx

from app.config import get_settings
from app.shared.logger import get_logger

logger = get_logger(__name__)


async def verify_connectivity() -> bool:
    """Return True if the Ollama server answers /api/tags right now."""

    base_url = get_settings().ollama_base_url.rstrip("/")
    url = f"{base_url}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(url)
        return response.status_code == 200
    except Exception:
        logger.warning("ollama.connectivity_check_failed", exc_info=True)
        return False


__all__ = ["verify_connectivity"]
