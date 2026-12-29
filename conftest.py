"""Pytest-wide test configuration.

Rule R-36: the app fails fast without real config. Tests are not
production — they need config values present, but the values
themselves are fake/local placeholders, never real secrets (Rule R-51:
nothing here is a real credential). This module runs before any
`app.*` import that pytest collects, so `get_settings()` never sees a
missing-variable error during CI (Blueprint Phase 1 CI skeleton,
Section 5.2 Stage 1).
"""

import os

_TEST_ENV: dict[str, str] = {
    "MONGODB_URI": "mongodb://localhost:27017/omnirag_test",
    "NEO4J_URI": "bolt://localhost:7687",
    "NEO4J_USERNAME": "neo4j",
    "NEO4J_PASSWORD": "test-password",
    "REDIS_URL": "redis://localhost:6379/0",
    # No NVIDIA_API_KEY: deliberate. The whole unit suite runs on the
    # no-key path, so every classifier test proves the rule-based
    # fallback (Blueprint 8.1 / R-95) works without an LLM. It is set
    # to the empty string, not left out: Settings reads `.env`, so a
    # real key on the developer's machine would otherwise make unit
    # tests call the live provider (a test that needed 26 s and failed
    # on the model's concept order is how this was found).
    # Rate limiting stays enabled in tests so the rate-limit enforcement
    # tests (auth, health) keep exercising the slowapi path; production
    # toggles it via .env (default true, false in dev).
    "RATE_LIMIT_ENABLED": "true",
    "NVIDIA_API_KEY": "",
    "NVIDIA_BASE_URL": "https://integrate.api.nvidia.com/v1",
    "NVIDIA_MODEL_FAST": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "NVIDIA_MODEL_SMART": "nvidia/nemotron-3.5-lightning-30b-a3b",
    "OLLAMA_BASE_URL": "http://localhost:11434",
    # Off by default in tests, matching production default: the suite must
    # not depend on the operator's choice here.
    "ALLOW_EXTERNAL_LLM_WITHOUT_OLLAMA": "false",
    "GOOGLE_CLIENT_ID": "test.apps.googleusercontent.com",
    "GOOGLE_CLIENT_SECRET": "test-secret",
    "GOOGLE_REDIRECT_URI": "http://localhost:3000/auth/callback",
    # Rule R-61/R-63: PyJWT with RS256 needs real PEM-formatted keys -
    # plain placeholder strings ("test-private-key") fail signing at
    # runtime, not at import time, so every JWT-touching test would
    # have silently never actually exercised the RS256 path until
    # someone ran one. This is a fixed, throwaway, test-only keypair -
    # never used outside this fixture, not a real secret (Rule R-51).
    "JWT_PRIVATE_KEY": (
        "-----BEGIN PRIVATE KEY-----\n"
        "MIIEvwIBADANBgkqhkiG9w0BAQEFAASCBKkwggSlAgEAAoIBAQDOFA2g4VzuVsxa\n"
        "75+hw9nmM7o1bAbOOvaLHNbtyEywzYthoPOY76b7ECZTDmXU/DAQlR6PQ7aPCbux\n"
        "MmDOVBtbOLT7pxZomcK5tJOczw5fE0yhETotpXgSTbdKr+dy8kwGCNv0X54sMuht\n"
        "Pq1YW6Sv7K8i4NV9LLJBiWYPHQ1uHcrXBWUDqdT+jRUA5ao8adjtydIGfLZQRola\n"
        "aAkRYlAu9ENG3F2qAjYu1VuWE7Oi/FzZ7zOSLLGjlg869safKGyuiMA9j3HNQIik\n"
        "Dh3sIM8bJ8CSkDG+IcOWULPRFCOKPuAzOJhCDs5Z1ztfxBS2k3Rd1x9106P+Haci\n"
        "XRLIA+YDAgMBAAECggEAQWptLxIKwV+NLBqfliaI70GhTN73RBTEeUFU2pM4APGm\n"
        "Wn3Qhc4hN9YXDEtoONU63rCvTDPm6f3hdiyzPRvGuUzFapLOErModHGlX+P8QGLs\n"
        "cr54tM+vT0QbOFqhQkQ2rL24MJj/qTEZxb/dH8yreOrNZ2lua3c6OIKIgqiqwDaj\n"
        "7+9XynxHd0vswUb3JhyB4rLBVPplRZLgv2SHCGzVDAGLbVFLNeN7EZ/rxXH7r9LT\n"
        "Xl79MlMTt7uMEDwJwxOMT+59Po0aP7WlX5m7My6Q/nl9d9p+MSpdzjwkRnTJXH8a\n"
        "hX0kHNI6IPac6biH2cK1WQmHnFF6Ql2RLlWaLgoRPQKBgQDshVzCLvLUEaHQ8Opb\n"
        "qZd5TQGGf9syLgHkbJdJmYVMTUcMjsjipyH0lU+qp4CbyJOr/dzZ0lv0dIXaD37B\n"
        "aDLGMVzE94D978ZbTzIBXOFLJtOh9sG6NQcQEAYJanTVlnJMZJGL/QGDRuzlNhHw\n"
        "olHX+z48v/RQbAxvopqoatwb3wKBgQDfDNxXbJcIwc6/OIOAE/3xDzxl7+Jerpym\n"
        "bUrIn8pkFS5AVmwP61hlhLz4IkeYuFJ9OQxuRW0sd0aNRLf9vmdbDLHYmI4jYFrg\n"
        "b9Bhb2kCAayalWIqIy0WEqmcCfwcDkNG9R4u/ZIPKWBWMhhbUMMmnHWyIsg9ek6m\n"
        "6+j5l+r6XQKBgQC3kuLlzG6obm77rqEXN8/bVAtlCwNkNRU+55GcjE1LZYdJleER\n"
        "Gcte/CxzNcK6JrmG+mhZn83DNFVXZENrdaZC8bkhH0C810dLQ3J6YE50d9Q2l0DR\n"
        "d6rdqrIkyL2ZsUVRSZU1488yxu/DD25pKHMBgX1SxWGosdQNKVWEdjwUXQKBgQDP\n"
        "pXZfQO1eLqbdJ6xsCLCIwMlWkLqpsF6PJQHQwck14O384Teanlrdr3QIgEks6LOK\n"
        "dhiXc7SOB8A7dXTgGWi4v5m1bVgtoN8ZP567hm84efyIsHcBiVvIx7j0VetI5xJE\n"
        "tZ7S2icmTDuuIta/8/CpOlDrdCv756ffB5INAhuz1QKBgQCR8Vjpyj/AEdqUyKcC\n"
        "A2aGAykAGeRvoX4014E6kvxNWiuHmAYqzMfMu1Pu6f/Yl/7c7q6gjBjR56Nx5t43\n"
        "TORyOv1zS7bY9O9RkldpLK+mP8eOnXo5jukozsGPZoK00jkjEnz9UwD3KpDH5dor\n"
        "AWBxNrSY3+VJhW1OGI7MaU+Kqw==\n"
        "-----END PRIVATE KEY-----\n"
    ),
    "JWT_PUBLIC_KEY": (
        "-----BEGIN PUBLIC KEY-----\n"
        "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAzhQNoOFc7lbMWu+focPZ\n"
        "5jO6NWwGzjr2ixzW7chMsM2LYaDzmO+m+xAmUw5l1PwwEJUej0O2jwm7sTJgzlQb\n"
        "Wzi0+6cWaJnCubSTnM8OXxNMoRE6LaV4Ek23Sq/ncvJMBgjb9F+eLDLobT6tWFuk\n"
        "r+yvIuDVfSyyQYlmDx0Nbh3K1wVlA6nU/o0VAOWqPGnY7cnSBny2UEaJWmgJEWJQ\n"
        "LvRDRtxdqgI2LtVblhOzovxc2e8zkiyxo5YPOvbGnyhsrojAPY9xzUCIpA4d7CDP\n"
        "GyfAkpAxviHDllCz0RQjij7gMziYQg7OWdc7X8QUtpN0XdcfddOj/h2nIl0SyAPm\n"
        "AwIDAQAB\n"
        "-----END PUBLIC KEY-----\n"
    ),
    "GITHUB_WEBHOOK_SECRET": "test-github-secret",
    "SLACK_SIGNING_SECRET": "test-slack-secret",
    # Optional Slack identity mapping: empty in unit tests so no test
    # calls the real Slack API from a developer's .env file.
    "SLACK_BOT_TOKEN": "",
    "SLACK_USER_MAP": "",
    "GRAPH_EXPANSION_HOPS": "2",
    "KTD_INACTIVITY_DAYS": "14",
    "FRONTEND_URL": "http://localhost:3000",
    "LOG_LEVEL": "INFO",
    "PORT": "3001",
    "NODE_ENV": "test",
}

for _key, _value in _TEST_ENV.items():
    os.environ.setdefault(_key, _value)

# Force the no-key path even when docker-compose or .env injects a real
# NVIDIA_API_KEY into the container environment (setdefault is a no-op
# for keys that already exist). Unit tests must never call the live
# provider.
os.environ["NVIDIA_API_KEY"] = ""

# Rule R-51/R-36 note: docker-compose.yml injects real MONGODB_URI
# into every omnirag-api container as an environment variable —
# including when pytest runs inside that same container.
# os.environ.setdefault() above is a no-op for keys that already
# exist, so the real MONGODB_URI (pointed at the live seeded
# `omnirag` database) was silently winning over the test-isolated
# `omnirag_test` database this file intends every test to use.
#
# The fix must only swap the *database name*, not the whole URI.
# Force-overriding the entire string back to
# "mongodb://localhost:27017/omnirag_test" (as an earlier version of
# this file did) throws away whatever host docker-compose.yml already
# set (the "mongodb" Docker-network service name) and silently
# reverts it to "localhost" - which only resolves to anything when
# pytest runs on the bare host, not inside the omnirag-api container
# itself. That breaks every MongoDB-touching integration test with
# ServerSelectionTimeoutError/ConnectionRefused the first time pytest
# actually runs where it's meant to run: inside the container, against
# whatever MongoDB image docker-compose.yml's mongodb service currently
# runs (mongo:7 as of this session's revert - see CHANGELOG "RESULT:
# mongodb-atlas-local retry (attempt 2) failed" - this logic is
# host-agnostic and was never actually tied to which image is running,
# only to whatever host/port docker-compose.yml sets). NEO4J_PASSWORD
# is deliberately NOT overridden at all, for the same host-preservation
# reason: these integration/health tests connect to the real Neo4j
# container, which uses the real docker-compose password, not a
# placeholder.
_existing_mongo_uri = os.environ["MONGODB_URI"]
if "/omnirag_test" not in _existing_mongo_uri:
    # Swap only the trailing "/omnirag" (or whatever default db name
    # is present) for "/omnirag_test", preserving host, port, and any
    # query string (e.g. ?directConnection=true) exactly as set.
    _base, _, _rest = _existing_mongo_uri.rpartition("/")
    _db_name, _, _query = _rest.partition("?")
    _new_rest = "omnirag_test" + ("?" + _query if _query else "")
    os.environ["MONGODB_URI"] = f"{_base}/{_new_rest}"
