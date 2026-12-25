from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "lodge" / "workspace_config.py"
SPEC = importlib.util.spec_from_file_location("lodge_workspace_config", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
WORKSPACE_CONFIG = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(WORKSPACE_CONFIG)


def test_workspace_env_uses_cloned_app_and_isolated_test_databases(tmp_path: Path) -> None:
    ports = {"roles": {"api": 20000, "frontend": 20001, "realtime": 20002, "prometheus": 20003}}

    WORKSPACE_CONFIG.write_workspace_env(
        tmp_path, "technical-debt", ports, "lodge_ws_technical_debt"
    )

    env = (tmp_path / ".lodge-workspace.env").read_text()
    assert "export LODGE_LOCAL_WORKTREE_KEY=technical_debt\n" in env
    assert "export LODGE_LOCAL_DB_NAME=lodge_ws_technical_debt\n" in env
    assert "export LODGE_LOCAL_TEST_DB_NAME=lodge_ws_technical_debt_test\n" in env
    assert (
        WORKSPACE_CONFIG.workspace_test_database(tmp_path / ".lodge-workspace.env")
        == "lodge_ws_technical_debt_test"
    )


def test_workspace_test_database_supports_old_workspace_files(tmp_path: Path) -> None:
    workspace_env = tmp_path / ".lodge-workspace.env"
    workspace_env.write_text("export LODGE_WORKSPACE_DB=lodge_ws_legacy\n")

    assert WORKSPACE_CONFIG.workspace_test_database(workspace_env) == "lodge_ws_legacy"
