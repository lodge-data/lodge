from __future__ import annotations

import json
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from backend.app_ide_runtime.manager import AppIdeRuntimeManager


def test_manifest_matches_shared_session_contract(runtime_manager, api_session) -> None:
    grant = api_session(
        metadata={
            "project_branch_id": "branch-id",
            "workspace_revision": 7,
        }
    )
    payload = json.loads(runtime_manager.store.manifest_path(grant.session_id).read_text())
    assert payload["schema"] == "lodge.app-ide-session.v1"
    assert payload["id"] == grant.session_id
    assert payload["workspace_path"] == str(
        runtime_manager.store.session_dir(grant.session_id) / "workspace"
    )
    assert payload["workspace_id"] == "workspace-id"
    assert payload["requested_workspace_id"] == "requested-workspace-id"
    assert payload["project_id"] == "project-id"
    assert payload["project_branch_id"] == "branch-id"
    assert payload["user_id"] == "user-id"
    assert payload["workspace_revision"] == 7
    assert payload["revoked"] is False
    assert (
        grant.fragment_token
        not in runtime_manager.store.manifest_path(grant.session_id).read_text()
    )
    assert grant.bootstrap_url == (
        f"/sessions/{grant.session_id}/#exchange_token={grant.fragment_token}"
    )


def test_workspace_path_must_be_real_directory_beneath_configured_root(
    runtime_manager,
    api_session,
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_grant = api_session(workspace_path=outside)
    with pytest.raises(ValueError, match="beneath workspace_root"):
        runtime_manager.ensure_started(outside_grant.session_id)

    target = runtime_manager.store.root / "target"
    target.mkdir()
    link = runtime_manager.store.root / "linked"
    os.symlink(target, link)
    linked_grant = api_session(workspace_path=link)
    with pytest.raises(ValueError, match="cannot be a symlink"):
        runtime_manager.ensure_started(linked_grant.session_id)


def test_stop_removes_exact_session_tree_and_is_idempotent(runtime_manager, api_session) -> None:
    grant = api_session()
    runtime_manager.ensure_started(grant.session_id)
    session_root = runtime_manager.store.session_dir(grant.session_id)
    token_path = (
        runtime_manager.store.session_dir(grant.session_id) / "runtime" / "connection-token"
    )
    assert token_path.exists()
    assert runtime_manager.stop_session(grant.session_id)
    assert not session_root.exists()
    assert runtime_manager.stop_session(grant.session_id)


def test_ensure_started_attaches_to_api_owned_manifest(runtime_manager, api_session) -> None:
    session_id = "00000000-0000-4000-8000-000000000123"
    api_session(session_id=session_id)
    session_root = runtime_manager.store.session_dir(session_id)

    started = runtime_manager.ensure_started(session_id)

    assert started.workspace_id == "workspace-id"
    assert started.socket_path == str(session_root / "runtime" / "server.sock")
    assert (session_root / "runtime" / "connection-token").stat().st_mode & 0o777 == 0o600
    assert not (session_root / "connection-token").exists()


def test_wait_for_socket_accepts_live_unix_socket() -> None:
    class LiveProcess:
        @staticmethod
        def poll():
            return None

    socket_path = Path("/tmp") / f"lodge-ide-{os.getpid()}.sock"
    socket_path.unlink(missing_ok=True)
    try:
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(socket_path))
            AppIdeRuntimeManager._wait_for_socket(LiveProcess(), socket_path)  # type: ignore[arg-type]
    finally:
        socket_path.unlink(missing_ok=True)


def test_ensure_started_removes_stale_readiness_marker(runtime_manager, api_session) -> None:
    grant = api_session()
    runtime_root = runtime_manager.store.session_dir(grant.session_id) / "runtime"
    runtime_root.mkdir()
    ready = runtime_root / "ready.json"
    ready.write_text('{"ready":true}', encoding="utf-8")

    runtime_manager.ensure_started(grant.session_id)

    assert not ready.exists()


def test_ensure_started_refuses_symlinked_runtime_credential(
    runtime_manager, api_session, tmp_path: Path
) -> None:
    grant = api_session()
    runtime_root = runtime_manager.store.session_dir(grant.session_id) / "runtime"
    runtime_root.mkdir()
    outside = tmp_path / "outside-secret"
    outside.write_text("unchanged", encoding="utf-8")
    os.symlink(outside, runtime_root / "connection-token")

    with pytest.raises(OSError):
        runtime_manager.ensure_started(grant.session_id)

    assert outside.read_text(encoding="utf-8") == "unchanged"


def test_ensure_started_refuses_symlinked_runtime_state(
    runtime_manager, api_session, tmp_path: Path
) -> None:
    grant = api_session()
    state_root = runtime_manager.store.session_dir(grant.session_id) / "runtime" / "state"
    state_root.mkdir(parents=True)
    outside = tmp_path / "outside-state"
    outside.mkdir()
    os.symlink(outside, state_root / "home")

    with pytest.raises(ValueError, match="runtime state entries"):
        runtime_manager.ensure_started(grant.session_id)


def test_api_update_and_exchange_preserve_both_owners_fields(runtime_manager, api_session) -> None:
    grant = api_session()
    barrier = Barrier(2)

    def exchange() -> None:
        barrier.wait()
        assert runtime_manager.store.exchange(grant.session_id, grant.fragment_token, "cookie")

    def api_update() -> None:
        barrier.wait()
        runtime_manager.store.update_api_fields(
            grant.session_id,
            {"workspace_revision": 9, "revoked": False},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(exchange), executor.submit(api_update)]
        for future in futures:
            future.result()

    manifest = runtime_manager.store.load(grant.session_id)
    assert manifest is not None
    assert manifest.workspace_revision == 9
    assert manifest.exchange_consumed
    assert runtime_manager.store.authorize_cookie(grant.session_id, "cookie")

    runtime_manager.store.revoke(grant.session_id)
    runtime_manager.store.update_api_fields(grant.session_id, {"revoked": False})
    manifest = runtime_manager.store.load(grant.session_id)
    assert manifest is not None and manifest.revoked


def test_different_sessions_start_concurrently(runtime_manager, api_session, monkeypatch) -> None:
    first = api_session()
    second = api_session()
    barrier = Barrier(2)
    start = runtime_manager._start_session

    def synchronized_start(session_id, manifest):
        barrier.wait(timeout=2)
        return start(session_id, manifest)

    monkeypatch.setattr(runtime_manager, "_start_session", synchronized_start)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(runtime_manager.ensure_started, first.session_id),
            executor.submit(runtime_manager.ensure_started, second.session_id),
        ]
        started = [future.result(timeout=3) for future in futures]

    assert {manifest.id for manifest in started} == {first.session_id, second.session_id}


def test_stale_runtime_save_cannot_reverse_revocation(runtime_manager, api_session) -> None:
    grant = api_session()
    stale = runtime_manager.store.load(grant.session_id)
    assert stale is not None

    runtime_manager.store.revoke(grant.session_id)
    stale.process_id = 123
    runtime_manager.store.save(stale)

    manifest = runtime_manager.store.load(grant.session_id)
    assert manifest is not None and manifest.revoked and manifest.revoked_at is not None


def test_dead_runtime_is_restartable_without_deleting_workspace(
    runtime_manager, api_session
) -> None:
    class DeadProcess:
        pid = 123

        @staticmethod
        def poll() -> int:
            return 1

    grant = api_session()
    runtime_manager.ensure_started(grant.session_id)
    workspace = runtime_manager.store.session_dir(grant.session_id) / "workspace"
    source = workspace / "src" / "main.tsx"
    source.write_text("const unsavedRecovery = true;", encoding="utf-8")
    runtime_root = runtime_manager.store.session_dir(grant.session_id) / "runtime"
    (runtime_root / "ready.json").write_text("{}", encoding="utf-8")
    runtime_manager._processes[grant.session_id] = DeadProcess()  # type: ignore[assignment]

    assert runtime_manager.reap() == [grant.session_id]

    assert source.read_text(encoding="utf-8") == "const unsavedRecovery = true;"
    assert not (runtime_root / "ready.json").exists()
    manifest = runtime_manager.store.load(grant.session_id)
    assert manifest is not None and manifest.active and manifest.process_id is None
    restarted = runtime_manager.ensure_started(grant.session_id)
    assert restarted.active


def test_runtime_capacity_is_released_by_reaping_dead_child(runtime_manager, api_session) -> None:
    class Process:
        pid = 123

        def __init__(self, status: int | None) -> None:
            self.status = status

        def poll(self) -> int | None:
            return self.status

    first = api_session()
    second = api_session()
    runtime_manager.max_sessions = 1
    runtime_manager._processes[first.session_id] = Process(None)  # type: ignore[assignment]

    with pytest.raises(RuntimeError, match="capacity reached"):
        runtime_manager.ensure_started(second.session_id)

    runtime_manager._processes[first.session_id] = Process(1)  # type: ignore[assignment]
    runtime_manager.reap()
    runtime_manager.ensure_started(second.session_id)
    assert runtime_manager.health()["available_sessions"] == 1


def test_runtime_capacity_is_released_by_explicit_stop(
    runtime_manager, api_session, monkeypatch
) -> None:
    class LiveProcess:
        pid = 123
        status: int | None = None

        def poll(self) -> int | None:
            return self.status

        def wait(self, *, timeout: int) -> int:
            del timeout
            self.status = 0
            return 0

    first = api_session()
    second = api_session()
    runtime_manager.max_sessions = 1
    runtime_manager._processes[first.session_id] = LiveProcess()  # type: ignore[assignment]
    monkeypatch.setattr("backend.app_ide_runtime.manager.os.killpg", lambda *_args: None)

    with pytest.raises(RuntimeError, match="capacity reached"):
        runtime_manager.ensure_started(second.session_id)

    runtime_manager.stop_session(first.session_id)
    runtime_manager.ensure_started(second.session_id)
    assert runtime_manager.health()["available_sessions"] == 1


def test_suspend_preserves_workspace_and_authorization(
    runtime_manager, api_session, monkeypatch
) -> None:
    class LiveProcess:
        pid = 123
        status: int | None = None

        def poll(self) -> int | None:
            return self.status

        def wait(self, *, timeout: int) -> int:
            del timeout
            self.status = 0
            return 0

    grant = api_session()
    runtime_manager.ensure_started(grant.session_id)
    assert runtime_manager.store.exchange(grant.session_id, grant.fragment_token, "cookie")
    session_root = runtime_manager.store.session_dir(grant.session_id)
    token_path = session_root / "runtime" / "connection-token"
    connection_token = token_path.read_text(encoding="utf-8")
    source = session_root / "workspace" / "src" / "main.tsx"
    source.write_text("const preservedAcrossDeploy = true;", encoding="utf-8")
    (session_root / "runtime" / "ready.json").write_text("{}", encoding="utf-8")
    runtime_manager._processes[grant.session_id] = LiveProcess()  # type: ignore[assignment]
    monkeypatch.setattr("backend.app_ide_runtime.manager.os.killpg", lambda *_args: None)

    assert runtime_manager.suspend_session(grant.session_id)

    assert source.read_text(encoding="utf-8") == "const preservedAcrossDeploy = true;"
    assert runtime_manager.store.authorize_cookie(grant.session_id, "cookie")
    assert token_path.read_text(encoding="utf-8") == connection_token
    assert not (session_root / "runtime" / "ready.json").exists()
    manifest = runtime_manager.store.load(grant.session_id)
    assert manifest is not None and manifest.active and manifest.process_id is None
    restarted = runtime_manager.ensure_started(grant.session_id)
    assert restarted.active
    assert token_path.read_text(encoding="utf-8") == connection_token
    assert runtime_manager.store.authorize_cookie(grant.session_id, "cookie")
