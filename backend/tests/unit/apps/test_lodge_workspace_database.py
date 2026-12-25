"""Workspace test databases start empty so pytest owns the whole schema."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[4] / "scripts" / "lodge" / "workspace_database.py"
SPEC = importlib.util.spec_from_file_location("lodge_workspace_database", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
WORKSPACE_DATABASE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WORKSPACE_DATABASE)


def test_workspace_test_database_does_not_clone_migrated_views(monkeypatch) -> None:
    monkeypatch.setattr(WORKSPACE_DATABASE, "postgres_is_up", lambda: True)
    monkeypatch.setattr(WORKSPACE_DATABASE, "psql", lambda _sql: SimpleNamespace(stdout="1"))
    calls: list[list[str]] = []

    def run(command: list[str], **_kwargs) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(WORKSPACE_DATABASE.subprocess, "run", run)
    WORKSPACE_DATABASE.clone_database("fresh")

    creates = [command for command in calls if command[0] == "createdb"]
    assert creates == [
        [
            "createdb", "-h", WORKSPACE_DATABASE.PSQL_HOST, "-p", WORKSPACE_DATABASE.PSQL_PORT,
            "-T", "lodge_workspace_template", "lodge_ws_fresh",
        ],
        [
            "createdb", "-h", WORKSPACE_DATABASE.PSQL_HOST, "-p", WORKSPACE_DATABASE.PSQL_PORT,
            "-T", "template0", "lodge_ws_fresh_test",
        ],
    ]
