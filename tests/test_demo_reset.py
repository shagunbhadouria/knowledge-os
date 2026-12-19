"""Safety checks for `make demo-reset` / scripts/demo_reset.py."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "demo_reset.py"


def _run(
    args: list[str], env_overrides: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, **env_overrides}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_refuses_when_node_env_is_not_development() -> None:
    result = _run(["--yes"], {"NODE_ENV": "production"})
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "NODE_ENV must be development" in output
    assert "embeddings" in output
    assert "raw_events" in output
    assert "generated_documents" in output


def test_refuses_without_yes_flag() -> None:
    result = _run([], {"NODE_ENV": "development"})
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "The --yes flag is required" in output
    assert "neo4j" in result.stdout.lower()
    assert "mongodb" in result.stdout.lower()
    assert "redis" in result.stdout.lower()
