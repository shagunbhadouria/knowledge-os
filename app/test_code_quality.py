"""Structural quality checks for Group 5.

The fix plan requires that no non-test function exceeds 50 lines and no
non-test file exceeds 300 lines. These tests scan the source with AST so
the limits stay enforced after the one-time refactor.
"""

from __future__ import annotations

import ast
from pathlib import Path

_MAX_FUNCTION_LINES = 50
_MAX_FILE_LINES = 300
_APP_ROOT = Path(__file__).resolve().parent


def _is_test_file(path: Path) -> bool:
    return path.name.startswith("test_") or path.name == "conftest.py"


def _source_files() -> list[Path]:
    return [path for path in sorted(_APP_ROOT.rglob("*.py")) if not _is_test_file(path)]


def test_no_non_test_function_exceeds_50_lines() -> None:
    offenders: list[str] = []
    for path in _source_files():
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                span = (node.end_lineno or node.lineno) - node.lineno + 1
                if span > _MAX_FUNCTION_LINES:
                    offenders.append(
                        f"{path.relative_to(_APP_ROOT)}:{node.lineno} "
                        f"{node.name} ({span} lines)"
                    )
    assert offenders == []


def test_no_non_test_file_exceeds_300_lines() -> None:
    offenders: list[str] = []
    for path in _source_files():
        line_count = len(path.read_text().splitlines())
        if line_count > _MAX_FILE_LINES:
            offenders.append(f"{path.relative_to(_APP_ROOT)} ({line_count} lines)")
    assert offenders == []
