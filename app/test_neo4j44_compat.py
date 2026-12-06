"""Compatibility guard: the pinned Neo4j server is 4.4.

The elementId function is a Neo4j 5 function and does not exist in 4.4, so
any call to it in app/ would re-introduce the "Unknown function" failure
the owner hit running the Phase 6 integration tests. This test scans the
whole app/ tree and fails if the forbidden token reappears, so it cannot
come back silently.

The check is lexical and deliberately strict: the forbidden token is the
function call form (the name followed by an opening paren). Writing the
name without the paren in a comment is allowed, which is why every reference
in the codebase's prose uses that spelling. If you genuinely need a
4.4-compatible id, use the node's application-generated uid (Decision and
Question) or its natural key.
"""

from __future__ import annotations

from pathlib import Path

_APP_DIR = Path(__file__).resolve().parent
# Built in two pieces so this file does not contain the forbidden
# contiguous token and scan itself as an offender.
_FORBIDDEN = "elementId" + "("


def test_no_element_id_function_calls_in_app() -> None:
    offenders: list[str] = []
    for path in sorted(_APP_DIR.rglob("*.py")):
        if path.name == Path(__file__).name:
            continue
        text = path.read_text(encoding="utf-8")
        if _FORBIDDEN in text:
            offenders.append(str(path.relative_to(_APP_DIR.parent)))

    assert not offenders, (
        "Neo4j 4.4 has no elementId function. Found a call to it in: "
        + ", ".join(offenders)
    )


def test_app_directory_contains_python_files() -> None:
    # Sanity check that the scan actually ran (an empty glob would pass the
    # first test vacuously).
    assert any(_APP_DIR.rglob("*.py"))
