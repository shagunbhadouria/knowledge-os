"""Shared fixtures for tests/ integration test modules.

Rule R-33: this fixture was duplicated inline in
tests/test_phase3_integration.py; when that file was split (Rule
R-16: it had grown to 531 lines) into
test_phase3_integration_infra.py, test_phase3_integration_seed_and_graph.py,
and test_phase3_integration_repositories.py, the fixture moved here
instead of being copy-pasted into all three — pytest auto-applies any
conftest.py fixture to every test module in the same directory (and
below), so `autouse=True` here reaches all three files identically to
how it reached every test in the single original file.
"""

from __future__ import annotations

import os

import pytest
from app.database import neo4j
from app.shared.limiter import limiter

# Integration fixtures wipe Neo4j, MongoDB and Redis. They must never do
# that unless the caller explicitly opts in (CI and isolated make targets).
DESTRUCTIVE_TESTS_ENV = "OMNIRAG_ALLOW_DESTRUCTIVE_TESTS"


def require_destructive_tests_allowed() -> None:
    """Refuse destructive cleanup unless the opt-in variable is set to 1."""

    if os.environ.get(DESTRUCTIVE_TESTS_ENV) != "1":
        raise RuntimeError(
            "Refusing to wipe integration test databases: set "
            f"{DESTRUCTIVE_TESTS_ENV}=1 for an isolated test stack."
        )


@pytest.fixture(autouse=True)
async def _clean_integration_state(request: pytest.FixtureRequest) -> None:
    """Wipe test databases before each integration test.

    Integration tests must never touch the developer's local data. This
    fixture cleans Neo4j, MongoDB and Redis, and skips the run when the
    configured database is not a *_test database.
    """

    limiter.reset()
    if not request.node.get_closest_marker("integration"):
        return

    require_destructive_tests_allowed()

    from app.config import get_settings

    settings = get_settings()

    # Guard: refuse to run integration tests against a non-test database.
    mongo_uri = settings.mongodb_uri
    db_name = mongo_uri.rsplit("/", 1)[-1].split("?", 1)[0]
    if not db_name.endswith("_test"):
        pytest.skip(
            f"integration tests require a *_test MongoDB database, got {db_name!r}"
        )

    # Neo4j cleanup (existing behaviour).
    driver = neo4j.get_driver()
    async with driver.session() as session:
        await session.run("MATCH (n) DETACH DELETE n")

    # MongoDB cleanup: drop all documents in every collection.
    from app.database import mongodb

    database = mongodb.get_database()
    for collection_name in await database.list_collection_names():
        await database[collection_name].delete_many({})

    # Redis cleanup: flush only the configured test database.
    from app.database import redis as redis_module

    await redis_module.get_client().flushdb()
