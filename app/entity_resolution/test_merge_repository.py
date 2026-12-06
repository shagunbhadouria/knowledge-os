"""Tests for the merge/alias Cypher helpers.

Mocked driver/session, same pattern as app/entity_resolution/test_repository.py
— no real Neo4j in the unit run. The queries' *behaviour* is covered by the
Phase 6 integration tests.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from app.entity_resolution import merge_repository


def _mock_driver() -> MagicMock:
    session = MagicMock()
    session.run = AsyncMock()
    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=session)
    session_cm.__aexit__ = AsyncMock(return_value=False)

    driver = MagicMock()
    driver.session = MagicMock(return_value=session_cm)
    return driver


async def _session(driver: MagicMock) -> MagicMock:
    session: MagicMock = await driver.session.return_value.__aenter__()
    return session


class TestGetEntitySnapshot:
    async def test_returns_aliases(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(
            return_value={"canonical_name": "Priya Sharma", "known_aliases": ["ps2024"]}
        )
        session.run = AsyncMock(return_value=result)

        snapshot = await merge_repository.get_entity_snapshot(
            "Priya Sharma", driver=driver
        )

        assert snapshot is not None
        assert snapshot.known_aliases == ["ps2024"]

    async def test_null_aliases_become_empty_list(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(
            return_value={"canonical_name": "Priya Sharma", "known_aliases": None}
        )
        session.run = AsyncMock(return_value=result)

        snapshot = await merge_repository.get_entity_snapshot(
            "Priya Sharma", driver=driver
        )

        assert snapshot is not None
        assert snapshot.known_aliases == []

    async def test_missing_entity_returns_none(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(return_value=None)
        session.run = AsyncMock(return_value=result)

        assert (
            await merge_repository.get_entity_snapshot("Ghost", driver=driver) is None
        )


class TestFindAliasRoot:
    async def test_returns_root_of_chain(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(return_value={"root": "Priya Sharma"})
        session.run = AsyncMock(return_value=result)

        root = await merge_repository.find_alias_root("ps2024", driver=driver)

        assert root == "Priya Sharma"

    async def test_unknown_name_returns_itself(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(return_value=None)
        session.run = AsyncMock(return_value=result)

        assert await merge_repository.find_alias_root("Ghost", driver=driver) == "Ghost"


class TestDeleteAliasOf:
    async def test_reports_whether_something_was_deleted(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(return_value={"deleted": 1})
        session.run = AsyncMock(return_value=result)

        assert (
            await merge_repository.delete_alias_of(
                "ps2024", "Priya Sharma", driver=driver
            )
            is True
        )

    async def test_no_relationship_is_false(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(return_value={"deleted": 0})
        session.run = AsyncMock(return_value=result)

        assert (
            await merge_repository.delete_alias_of(
                "ps2024", "Priya Sharma", driver=driver
            )
            is False
        )

    async def test_no_record_is_false(self) -> None:
        driver = _mock_driver()
        session = await _session(driver)
        result = MagicMock()
        result.single = AsyncMock(return_value=None)
        session.run = AsyncMock(return_value=result)

        assert (
            await merge_repository.delete_alias_of(
                "ps2024", "Priya Sharma", driver=driver
            )
            is False
        )
