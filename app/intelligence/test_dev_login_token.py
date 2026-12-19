"""The dev login token script must refuse to run in production (Group C2)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev_login_token.py"


def test_dev_login_token_refuses_in_production() -> None:
    env = {**os.environ, "NODE_ENV": "production"}
    result = subprocess.run(
        [sys.executable, str(_SCRIPT), "--email", "priya@omnirag.local"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 1
    assert "disabled when NODE_ENV=production" in result.stderr
    assert result.stdout.strip() == ""
