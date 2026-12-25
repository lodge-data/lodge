"""Tests for the host-native dev-local environment wrapper."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "dev-local-env.sh"
RUNTIME_SCRIPT = ROOT / "scripts" / "dev-local-backend-runtime.sh"


def test_dev_local_env_uses_worktree_storage_by_default() -> None:
    env = _base_env()

    exports = _printed_exports(env)

    assert exports["LODGE_STORAGE_ROOT"] == f"{_home(env)}/.lodge/dev-local/{_state_key()}/data"
    assert exports["LODGE_BACKUP_DIR"] == f"{_home(env)}/.lodge/dev-local/{_state_key()}/backups"
    assert exports["LODGE_LOCAL_STATE_DIR"] == f"{_home(env)}/.lodge/dev-local/{_state_key()}"
    assert exports["LODGE_WORKER_BROKER_NAMESPACE"] == f"dramatiq_{_state_key()}"


def test_backend_runtime_copies_packages_and_reuses_prepared_environment(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    uv_log = tmp_path / "uv.log"
    fake_uv = fake_bin / "uv"
    fake_uv.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
printf '%s|%s\\n' "${UV_LINK_MODE:-}" "$*" >>"$FAKE_UV_LOG"
if [ "$1" = "venv" ]; then
  mkdir -p "$4/bin"
  printf '#!/usr/bin/env bash\\nexit 0\\n' >"$4/bin/python"
  chmod +x "$4/bin/python"
fi
if [ "$1" = "pip" ]; then
  test -f backend/vendor/unstructured-0.27.5-py3-none-any.whl
fi
"""
    )
    fake_uv.chmod(0o755)
    env = _base_env(
        HOME=str(tmp_path / "home"),
        PATH=f"{fake_bin}:{os.environ['PATH']}",
        FAKE_UV_LOG=str(uv_log),
    )

    subprocess.run([str(RUNTIME_SCRIPT), "prepare"], cwd=tmp_path, env=env, check=True)
    subprocess.run([str(RUNTIME_SCRIPT), "prepare"], cwd=ROOT, env=env, check=True)

    calls = uv_log.read_text().splitlines()
    assert len(calls) == 3
    assert calls[0].startswith("|venv --python 3.12 ")
    assert calls[1].startswith("copy|pip sync --python ")
    assert calls[2].startswith("|pip install --python ")
    assert " --no-deps -e ./oss/" in calls[2]


def test_dev_local_env_derives_storage_key_from_explicit_local_database_url() -> None:
    env = _base_env(
        LODGE_DATABASE_URL="postgresql://127.0.0.1:5432/lodge_lodge_oss",
    )

    exports = _printed_exports(env)

    _assert_runtime_database(exports, "postgresql://127.0.0.1:5432/lodge_lodge_oss")
    assert exports["LODGE_STORAGE_ROOT"] == f"{_home(env)}/.lodge/dev-local/lodge_oss/data"
    assert exports["LODGE_BACKUP_DIR"] == f"{_home(env)}/.lodge/dev-local/lodge_oss/backups"
    assert exports["LODGE_WORKER_BROKER_NAMESPACE"] == "dramatiq_lodge_oss"


def test_dev_local_env_uses_the_reserved_workspace_database() -> None:
    env = _base_env(LODGE_WORKSPACE_DB="lodge_ws_reserved", LODGE_LOCAL_WORKTREE_KEY="reserved")
    env.pop("LODGE_DATABASE_URL")
    exports = _printed_exports(env)
    _assert_runtime_database(exports, "postgresql://127.0.0.1:5432/lodge_ws_reserved")
    assert exports["TEST_DATABASE_URL"] == "postgresql://127.0.0.1:5432/lodge_ws_reserved_test"


def test_explicit_local_database_name_overrides_the_workspace_database() -> None:
    env = _base_env(LODGE_WORKSPACE_DB="lodge_ws_reserved", LODGE_LOCAL_DB_NAME="lodge_override")
    env.pop("LODGE_DATABASE_URL")
    exports = _printed_exports(env)
    _assert_runtime_database(exports, "postgresql://127.0.0.1:5432/lodge_override")
    assert exports["TEST_DATABASE_URL"] == "postgresql://127.0.0.1:5432/lodge_override_test"


def test_dev_local_env_derives_storage_key_from_explicit_local_db_name() -> None:
    env = _base_env(LODGE_LOCAL_DB_NAME="lodge_dev_main")

    exports = _printed_exports(env)

    _assert_runtime_database(exports, "postgresql://127.0.0.1:5432/lodge_dev_main")
    assert exports["LODGE_STORAGE_ROOT"] == f"{_home(env)}/.lodge/dev-local/dev_main/data"
    assert exports["LODGE_BACKUP_DIR"] == f"{_home(env)}/.lodge/dev-local/dev_main/backups"


def test_dev_local_env_keeps_explicit_storage_override() -> None:
    env = _base_env(
        LODGE_DATABASE_URL="postgresql://127.0.0.1:5432/lodge_lodge_oss",
        LODGE_STORAGE_ROOT="/tmp/lodge-custom-storage",
    )

    exports = _printed_exports(env)

    assert exports["LODGE_STORAGE_ROOT"] == "/tmp/lodge-custom-storage"


def test_dev_local_env_keeps_explicit_backup_dir_override() -> None:
    env = _base_env(
        LODGE_DATABASE_URL="postgresql://127.0.0.1:5432/lodge_lodge_oss",
        LODGE_BACKUP_DIR="/tmp/lodge-custom-backups",
    )

    exports = _printed_exports(env)

    assert exports["LODGE_BACKUP_DIR"] == "/tmp/lodge-custom-backups"


def test_dev_local_env_keeps_explicit_worktree_key_override() -> None:
    env = _base_env(
        LODGE_DATABASE_URL="postgresql://127.0.0.1:5432/lodge_lodge_oss",
        LODGE_LOCAL_WORKTREE_KEY="manual_key",
    )

    exports = _printed_exports(env)

    assert exports["LODGE_STORAGE_ROOT"] == f"{_home(env)}/.lodge/dev-local/manual_key/data"
    assert exports["LODGE_WORKER_BROKER_NAMESPACE"] == "dramatiq_manual_key"


def test_dev_local_env_keeps_explicit_worker_broker_namespace() -> None:
    env = _base_env(LODGE_WORKER_BROKER_NAMESPACE="shared_worker_pool")

    exports = _printed_exports(env)

    assert exports["LODGE_WORKER_BROKER_NAMESPACE"] == "shared_worker_pool"


def test_worker_broker_uses_the_derived_worktree_namespace() -> None:
    env = _base_env()
    env.update(_printed_exports(env))

    output = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import backend.workers; print(backend.workers.broker.namespace)",
        ],
        cwd=ROOT,
        env=env,
        text=True,
    )

    assert output.strip() == f"dramatiq_{_state_key()}"


def _printed_exports(env: dict[str, str]) -> dict[str, str]:
    output = subprocess.check_output(
        [str(SCRIPT), "--print"],
        cwd=ROOT,
        env=env,
        text=True,
    )
    exports: dict[str, str] = {}
    for line in output.splitlines():
        if not line.startswith("export "):
            continue
        name, value = line.removeprefix("export ").split("=", 1)
        exports[name] = shlex.split(value)[0]
    return exports


def _assert_runtime_database(exports: dict[str, str], owner_url: str) -> None:
    assert exports["LODGE_DATABASE_MIGRATION_URL"] == owner_url
    assert exports["LODGE_DATABASE_URL"] == f"{owner_url}?options=-c%20role%3Dlodge_app"


def _base_env(**updates: str) -> dict[str, str]:
    keep = {
        "HOME",
        "PATH",
        "SHELL",
        "TMPDIR",
    }
    env = {key: value for key, value in os.environ.items() if key in keep}
    db_name = updates.get("LODGE_LOCAL_DB_NAME", f"lodge_{_state_key()}")
    env["LODGE_DATABASE_URL"] = f"postgresql://127.0.0.1:5432/{db_name}"
    env.update(updates)
    return env


def _home(env: dict[str, str]) -> str:
    return env["HOME"]


def _state_key() -> str:
    return "".join(char if char.isalnum() else "_" for char in ROOT.name.lower()).strip("_")
