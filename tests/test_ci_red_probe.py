"""Temporary probe for Phase 1: proves a failing test turns CI red.

Deleted in the next commit; it is not part of the test suite.
"""


def test_ci_is_wired_to_pytest() -> None:
    assert 1 == 2, "deliberate failure: phase 1 CI probe"
