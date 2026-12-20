"""Web search provider contract and NOVADA implementation.

Only API-returned title, url and snippet are used. No page is fetched.
The outbound request goes only to the allowlisted provider host.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from app.config import get_settings
from app.shared.constants import (
    OUTBOUND_HTTPS_ALLOWLIST,
    WEB_SEARCH_ENGINE,
    WEB_SEARCH_PROVIDER_URL,
)


@dataclass(frozen=True)
class WebResult:
    """One search result returned by the provider."""

    title: str
    url: str
    domain: str
    snippet: str
    retrieved_at: datetime


class WebSearchProvider(Protocol):
    """Contract every web search provider implements."""

    async def search(self, query: str, limit: int) -> list[WebResult]: ...


class NovadaSearchProvider:
    """NOVADA Scraper API search adapter (title/url/snippet only)."""

    def __init__(
        self,
        *,
        api_key: str,
        timeout_seconds: float,
        url: str = WEB_SEARCH_PROVIDER_URL,
    ) -> None:
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._url = url

    def _check_host(self) -> None:
        parsed = urlparse(self._url)
        if parsed.scheme != "https" or parsed.hostname not in OUTBOUND_HTTPS_ALLOWLIST:
            raise ValueError(f"web search host not allowlisted: {parsed.hostname}")

    async def search(self, query: str, limit: int) -> list[WebResult]:
        self._check_host()
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }
        params = {"q": query, "engine": WEB_SEARCH_ENGINE}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(self._url, params=params, headers=headers)
            response.raise_for_status()
            body: Any = response.json()
        rows = body.get("organic_results") if isinstance(body, dict) else None
        return _parse_results(rows if isinstance(rows, list) else [], limit)


def _parse_results(rows: list[Any], limit: int) -> list[WebResult]:
    """Map provider rows to WebResult; skip rows without title or url."""
    now = datetime.now(UTC)
    results: list[WebResult] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or row.get("link") or "").strip()
        title = str(row.get("title") or "").strip()
        snippet = str(row.get("snippet") or row.get("description") or "").strip()
        if not url or not title:
            continue
        domain = urlparse(url).hostname or ""
        results.append(
            WebResult(
                title=title,
                url=url,
                domain=domain,
                snippet=snippet,
                retrieved_at=now,
            )
        )
        if len(results) >= limit:
            break
    return results


def validate_web_search_config(settings: Any | None = None) -> None:
    """Validate web fallback settings on startup only when enabled."""
    active = settings or get_settings()
    if not active.web_fallback_enabled:
        return
    if not active.novada_api_key or not active.novada_api_key.strip():
        raise ValueError("WEB_FALLBACK_ENABLED=true requires NOVADA_API_KEY to be set")
    if active.web_search_timeout_seconds <= 0:
        raise ValueError("WEB_SEARCH_TIMEOUT_SECONDS must be positive")
    if active.web_search_max_results < 1:
        raise ValueError("WEB_SEARCH_MAX_RESULTS must be at least 1")
    parsed = urlparse(WEB_SEARCH_PROVIDER_URL)
    if parsed.scheme != "https" or parsed.hostname not in OUTBOUND_HTTPS_ALLOWLIST:
        raise ValueError(f"web search host not allowlisted: {parsed.hostname}")


def get_provider() -> WebSearchProvider:
    """Build the configured provider after validating settings."""
    settings = get_settings()
    validate_web_search_config(settings)
    return NovadaSearchProvider(
        api_key=settings.novada_api_key or "",
        timeout_seconds=settings.web_search_timeout_seconds,
    )


__all__ = [
    "NovadaSearchProvider",
    "WebResult",
    "WebSearchProvider",
    "get_provider",
    "validate_web_search_config",
]
