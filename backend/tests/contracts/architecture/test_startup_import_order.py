"""Startup entry points import in a fresh process.

Importing a package in the middle of an import cycle works or fails depending on
which module was loaded first, so a test session that already imported the app
cannot see the failure a container hits when it starts.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]

ENTRY_POINTS = {
    "migrations": (
        "from alembic.config import Config; from alembic.script import ScriptDirectory; "
        "ScriptDirectory.from_config(Config('backend/alembic.ini')).get_heads()"
    ),
    "api": "import backend.main",
    "worker": "import backend.workers",
}


@pytest.mark.parametrize("statement", ENTRY_POINTS.values(), ids=ENTRY_POINTS.keys())
def test_entry_point_imports_in_a_fresh_process(statement: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", statement],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
