"""Pydantic Settings singleton for validated runtime configuration.

Rule R-36: the application must fail fast on startup with a clear error
message if any required environment variable is missing or malformed.
All other modules import `settings` from here — never read os.environ
directly (Rule R-19).
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration, sourced from environment variables.

    Every field below is required per Blueprint 7.1 unless a default is
    given. Pydantic Settings raises a ValidationError automatically on
    import if a required variable is missing — this IS the fail-fast
    behaviour Rule R-36 requires. No manual "if not X: raise" checks
    are needed for presence; add custom validators only for format
    checks beyond presence.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Databases
    # Defaults match conftest.py unit-suite localhost placeholders so a
    # bare `import app.config` (before conftest.py runs) never tries to
    # resolve the Docker-internal hostnames from .env/.env.example.
    # Env vars override these in every real path (production, docker-
    # compose, integration tests, CI).
    mongodb_uri: str = Field(
        default="mongodb://localhost:27017/omnirag_test",
        alias="MONGODB_URI",
    )
    neo4j_uri: str = Field(
        default="bolt://localhost:7687",
        alias="NEO4J_URI",
    )
    neo4j_username: str = Field(
        default="neo4j",
        alias="NEO4J_USERNAME",
    )
    neo4j_password: str = Field(
        default="test-password",
        alias="NEO4J_PASSWORD",
    )
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        alias="REDIS_URL",
    )

    # LLM providers
    #
    # NVIDIA Nemotron via its OpenAI-compatible endpoint (Decision Log,
    # 2026-12-06). Deliberately NOT a required field: the owner has no
    # key yet, and Blueprint 8.1 / Rule R-95 require the app to run on
    # the classifier's rule-based fallback when no LLM is available.
    # `None` is the explicit "no key configured" state that
    # app/graph/classifier.py checks before ever attempting a call.
    nvidia_api_key: str | None = Field(default=None, alias="NVIDIA_API_KEY")
    # Base URL and model IDs come from the environment only - no model
    # name is hard-coded anywhere in app/ (Blueprint 7.1). Changing the
    # model is a deploy-time env change, never a code change.
    nvidia_base_url: str = Field(alias="NVIDIA_BASE_URL")
    nvidia_model_fast: str = Field(alias="NVIDIA_MODEL_FAST")
    nvidia_model_smart: str = Field(alias="NVIDIA_MODEL_SMART")
    ollama_base_url: str = Field(alias="OLLAMA_BASE_URL")
    ollama_enabled: bool = Field(default=True, alias="OLLAMA_ENABLED")
    # When Ollama (the local privacy classifier) is down, external LLM
    # calls are skipped for the event by default: the keyword check ran,
    # but nothing local vetted the text. Setting this true keeps the
    # NVIDIA path for content the keyword check did not mark sensitive or
    # HR. Sensitive/HR content is excluded before this setting matters.
    allow_external_llm_without_ollama: bool = Field(
        default=False, alias="ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA"
    )

    # Auth
    google_client_id: str = Field(alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field(alias="GOOGLE_CLIENT_SECRET")
    google_redirect_uri: str = Field(alias="GOOGLE_REDIRECT_URI")
    # Email/domain allowlist for Google sign-in (Group 4). Comma-separated.
    # Empty means allow all (backward compatible).
    allowed_emails: str = Field(default="", alias="ALLOWED_EMAILS")
    allowed_domains: str = Field(default="", alias="ALLOWED_DOMAINS")
    google_allowed_emails: str = Field(default="", alias="GOOGLE_ALLOWED_EMAILS")
    google_allowed_domains: str = Field(default="", alias="GOOGLE_ALLOWED_DOMAINS")
    jwt_private_key: str = Field(alias="JWT_PRIVATE_KEY")
    jwt_public_key: str = Field(alias="JWT_PUBLIC_KEY")
    jwt_algorithm: str = Field(default="RS256", alias="JWT_ALGORITHM")
    jwt_access_token_expiry_minutes: int = Field(
        default=15, alias="JWT_ACCESS_TOKEN_EXPIRY_MINUTES"
    )
    jwt_refresh_token_expiry_days: int = Field(
        default=7, alias="JWT_REFRESH_TOKEN_EXPIRY_DAYS"
    )

    # Webhook validation
    github_webhook_secret: str = Field(alias="GITHUB_WEBHOOK_SECRET")
    slack_signing_secret: str = Field(alias="SLACK_SIGNING_SECRET")

    # Slack identity mapping (optional): users.info token, or a JSON map of
    # Slack user id -> display name. Neither set means raw ids are kept.
    slack_bot_token: str | None = Field(default=None, alias="SLACK_BOT_TOKEN")
    slack_user_map: str = Field(default="", alias="SLACK_USER_MAP")

    # Graph / intelligence tuning
    #
    # ENTITY_MERGE_THRESHOLD was a Settings field from Phase 2 that no code
    # ever read — the resolver compares against
    # app.shared.constants.ENTITY_AUTO_MERGE_THRESHOLD. Removed in Phase 6
    # rather than left as a second, silently divergent source for the same
    # threshold (Rule R-33); the env var is gone from .env.example, CI and
    # docker-compose too. Change the constant, not an env var.
    graph_expansion_hops: int = Field(alias="GRAPH_EXPANSION_HOPS")
    ktd_inactivity_days: int = Field(alias="KTD_INACTIVITY_DAYS")

    # Web-search fallback (Step 7, Blueprint 2.4 / 2.5 A10)
    web_fallback_enabled: bool = Field(default=False, alias="WEB_FALLBACK_ENABLED")
    novada_api_key: str | None = Field(default=None, alias="NOVADA_API_KEY")
    web_search_timeout_seconds: float = Field(
        default=5.0, alias="WEB_SEARCH_TIMEOUT_SECONDS"
    )
    web_search_max_results: int = Field(default=5, alias="WEB_SEARCH_MAX_RESULTS")

    # Rate limiting (Blueprint 5.1). Defaults to enabled; set false in dev
    # so scripts and local testing are not throttled by the 30/min limit.
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")

    # Runtime
    frontend_url: str = Field(alias="FRONTEND_URL")
    log_level: str = Field(alias="LOG_LEVEL")
    port: int = Field(alias="PORT")
    node_env: str = Field(alias="NODE_ENV")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide Settings singleton.

    lru_cache ensures env vars are read and validated exactly once per
    process, on first access — not at module import time (Rule: no
    module-level side effects / no DB or env calls at import time).
    """

    return Settings()
