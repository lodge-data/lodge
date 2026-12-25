"""Workspace environment-file generation and lookup."""

from __future__ import annotations

from pathlib import Path


def write_workspace_env(workspace: Path, name: str, ports: dict, database: str) -> None:
    """Write the ports and databases consumed by local development scripts."""

    roles = ports["roles"]
    (workspace / ".lodge-workspace.env").write_text(
        "# Written by `lodge workspace create`. Ports here are reserved for this\n"
        "# worktree in ~/.lodge/state/ports.json, so no two workspaces collide.\n"
        f"export LODGE_WORKSPACE_NAME={name}\n"
        f"export LODGE_API_PORT={roles['api']}\n"
        f"export LODGE_FRONTEND_PORT={roles['frontend']}\n"
        f"export LODGE_REALTIME_PORT={roles['realtime']}\n"
        f"export LODGE_DRAMATIQ_PROMETHEUS_PORT={roles['prometheus']}\n"
        f"export LODGE_LOCAL_WORKTREE_KEY={name.replace('-', '_')}\n"
        f"export LODGE_LOCAL_DB_NAME={database}\n"
        f"export LODGE_LOCAL_TEST_DB_NAME={database}_test\n"
        f"export VITE_API_TARGET=http://127.0.0.1:{roles['api']}\n"
        f"export LODGE_WORKSPACE_DB={database}\n"
    )


def workspace_test_database(workspace_env: Path) -> str | None:
    """Return the isolated test database, with compatibility for old workspaces."""

    if not workspace_env.exists():
        return None
    exports = {
        key: value
        for line in workspace_env.read_text().splitlines()
        if line.startswith("export ") and "=" in line
        for key, value in [line.removeprefix("export ").split("=", 1)]
    }
    return exports.get("LODGE_LOCAL_TEST_DB_NAME") or exports.get("LODGE_WORKSPACE_DB")
