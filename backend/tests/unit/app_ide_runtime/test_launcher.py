from __future__ import annotations

import asyncio
import re
import resource
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from backend.app_ide_runtime import launcher, runtime_service
from backend.app_ide_runtime.launcher import (
    DISABLED_BUILTIN_EXTENSIONS,
    SAFE_ENV,
    build_bwrap_command,
    launch_runtime,
)


def test_launcher_uses_network_namespace_and_only_expected_host_binds(tmp_path: Path) -> None:
    executable = tmp_path / "openvscode"
    source = tmp_path / "source"
    control = tmp_path / "control"
    for path in (executable, source, control):
        path.mkdir()
    for name in ("home", "cache", "config", "data"):
        (control / "state" / name).mkdir(parents=True, exist_ok=True)
    command = build_bwrap_command(
        executable_root=executable,
        source_root=source,
        control_root=control,
        session_id="00000000-0000-4000-8000-000000000123",
        server_base_path="/sessions/00000000-0000-4000-8000-000000000123/ide",
        bwrap="/usr/bin/bwrap",
    )
    for namespace in ("--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-net"):
        assert namespace in command
    assert "--bounding-set=-all" in command
    assert "--no-new-privs" in command
    assert "--unshare-user" not in command
    assert "--share-net" not in command
    assert "--without-connection-token" not in command
    assert command.count("--bind") == 6
    assert str(source.resolve()) in command
    assert str(control.resolve()) in command
    for name in ("home", "cache", "config", "data"):
        assert str((control / "state" / name).resolve()) in command
    assert "/run/lodge-sandbox" not in command
    assert "/sandbox-jobs" not in command
    assert "/app/data" not in command
    assert "/var/run/docker.sock" not in command
    assert "--connection-token-file" in command
    assert "--disable-workspace-trust" in command
    assert command.count("--disable-extension") == len(DISABLED_BUILTIN_EXTENSIONS)
    for extension_id in DISABLED_BUILTIN_EXTENSIONS:
        assert extension_id in command
    assert command[command.index("--default-folder") + 1] == "/workspace"
    assert "--socket-path" in command
    assert command[command.index("--server-base-path") + 1] == (
        "/sessions/00000000-0000-4000-8000-000000000123/ide"
    )
    session_env = command.index("LODGE_APP_IDE_SESSION_ID")
    assert command[session_env + 1] == "00000000-0000-4000-8000-000000000123"


def test_child_environment_is_allowlisted_not_inherited(monkeypatch, tmp_path) -> None:
    budget = tmp_path / "pids.max"
    budget.write_text("256")
    monkeypatch.setattr(launcher, "PIDS_LIMIT_PATH", budget)
    monkeypatch.setenv("LODGE_DATABASE_URL", "must-not-leak")
    monkeypatch.setenv("LODGE_REDIS_URL", "must-not-leak")
    captured = {}

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured.update(kwargs)
        kwargs["preexec_fn"]()
        return object()

    with (
        patch("backend.app_ide_runtime.launcher.shutil.which", return_value="/usr/bin/bwrap"),
        patch("backend.app_ide_runtime.launcher.subprocess.Popen", side_effect=fake_popen),
        patch("backend.app_ide_runtime.launcher.resource.setrlimit") as setrlimit,
    ):
        launch_runtime(["/usr/bin/bwrap", "--unshare-all", "--", "/bin/true"])

    assert captured["env"] == SAFE_ENV
    assert "LODGE_DATABASE_URL" not in captured["env"]
    assert "LODGE_REDIS_URL" not in captured["env"]
    assert captured["stdin"] is subprocess.DEVNULL
    assert captured["stdout"] is subprocess.DEVNULL
    assert captured["stderr"] is subprocess.STDOUT
    assert captured["start_new_session"] is True
    assert callable(captured["preexec_fn"])
    applied = {call.args[0] for call in setrlimit.call_args_list}
    assert applied == {resource.RLIMIT_CPU, resource.RLIMIT_FSIZE, resource.RLIMIT_NOFILE}


def test_openvscode_archive_is_version_and_architecture_hash_pinned() -> None:
    dockerfile = Path("docker/app-ide/Dockerfile").read_text()
    # The image is multi-stage: a throwaway node stage builds the patched
    # modules, and only the last stage is shipped. Rules about what the
    # runtime may contain apply to that stage, not to the builder.
    runtime_stage = dockerfile.rsplit("\nFROM ", 1)[-1]
    assert "OPENVSCODE_VERSION=1.109.5" in dockerfile
    assert "b433bf4f0227321a7014d8460d10a8f958adc0f45aa79bd889e84e65e8f88363" in dockerfile
    assert "36d9c14036489b63de84ebace837fcacf7e60e669a0dc715802c5443684ea4dc" in dockerfile
    assert "sha256sum --check --strict" in dockerfile
    assert ":latest" not in dockerfile
    assert "backend.app_ide_runtime.gateway:create_app" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "backend/requirements.lock" not in dockerfile
    assert "COPY backend/app_ide_runtime/" in dockerfile
    assert "curate-workbench.py /opt/openvscode-server" in dockerfile
    # Individual bundled extensions are removed by name; the extensions
    # directory itself must survive, or the editor ships with none.
    assert not re.search(r"rm -rf [^\n]*/opt/openvscode-server/extensions(?=\s|$)", dockerfile)
    assert "ripgrep" in dockerfile
    assert " npm " not in runtime_stage
    assert " git " in dockerfile


def test_bundled_save_bridge_flushes_buffers_and_acks_atomically() -> None:
    extension = Path("docker/app-ide/lodge-save-bridge/extension.js").read_text()
    assert "vscode.workspace.saveAll(false)" in extension
    assert "save-request.json" in extension
    assert "save-ack.json" in extension
    assert "fs.promises.rename(temporary, ACK_PATH)" in extension
    assert "lodge.app-ide-save-request.v1" in extension
    assert "lodge.app-ide-save-ack.v1" in extension
    assert "lodge.app-ide-ready.v1" in extension
    assert "LODGE_APP_IDE_SESSION_ID" in extension
    assert "workbench.action.closeAuxiliaryBar" in extension
    assert "workbench.action.closeAllEditors" in extension
    assert "applyThemePolicy" in extension
    assert "'autoDetectColorScheme'" in extension
    assert "'preferredDarkColorTheme'" in extension
    assert "'preferredLightColorTheme'" in extension
    assert "vscode.workspace.fs.readDirectory(folder.uri)" in extension
    assert "workbench.files.action.refreshFilesExplorer" in extension
    assert "vscode.window.showTextDocument" in extension
    assert "fs.promises.rename(temporary, READY_PATH)" in extension
    policy = Path("docker/app-ide/curate-workbench.py").read_text()
    for setting in (
        "chat.disableAIFeatures",
        "extensions.autoUpdate",
        "remote.autoForwardPorts",
        "telemetry.telemetryLevel",
        "window.autoDetectColorScheme",
        "workbench.browser.enableRemoteProxy",
        "workbench.preferredDarkColorTheme",
        "workbench.preferredLightColorTheme",
        "workbench.startupEditor",
    ):
        assert setting in policy


@pytest.mark.parametrize("value", ["max", "257", "0", "invalid", None])
def test_launch_refuses_an_unbounded_or_oversized_pid_cgroup(monkeypatch, tmp_path, value):
    budget = tmp_path / "pids.max"
    if value is not None:
        budget.write_text(value)
    monkeypatch.setattr(launcher, "PIDS_LIMIT_PATH", budget)
    monkeypatch.setattr(launcher.shutil, "which", lambda _: "/usr/bin/bwrap")
    with patch.object(launcher.subprocess, "Popen") as popen:
        with pytest.raises(RuntimeError, match="cgroup process limit"):
            launch_runtime(["/usr/bin/bwrap", "--", "/bin/true"])
        popen.assert_not_called()


def test_runtime_startup_refuses_unbounded_pids_before_touching_shared_files(monkeypatch, tmp_path):
    budget = tmp_path / "pids.max"
    budget.write_text("max")
    shared = tmp_path / "sessions"
    monkeypatch.setattr(launcher, "PIDS_LIMIT_PATH", budget)
    monkeypatch.setenv("LODGE_APP_IDE_SHARED_ROOT", str(shared))
    with pytest.raises(RuntimeError, match="finite cgroup process limit"):
        asyncio.run(runtime_service.run())
    assert not shared.exists()


def test_compose_bounds_the_editor_pool_to_its_process_budget():
    compose = yaml.safe_load(Path("docker-compose.yml").read_text())
    maximum = compose["services"]["app-ide-runtime"]["pids_limit"]
    assert 0 < maximum <= launcher.RuntimeLimits().processes
