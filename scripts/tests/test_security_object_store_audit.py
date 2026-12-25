"""Operator isolation, private credentials and cancellation-safe runtime scope."""

import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location(
    "object_audit_launcher", Path(__file__).parents[1] / "security/security-object-store-audit.py"
)
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)


def test_unprivileged_operator_cannot_inspect_runtime_or_create_reports(monkeypatch, tmp_path):
    inspect = Mock()
    monkeypatch.setattr(launcher.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(launcher.subprocess, "check_output", inspect)
    monkeypatch.setattr(launcher, "REPORT_ROOT", tmp_path / "reports")
    with pytest.raises(PermissionError):
        launcher.main()
    inspect.assert_not_called()
    assert not launcher.REPORT_ROOT.exists()


@pytest.mark.parametrize("multiline", [False, True])
def test_credentials_are_private_and_deleted_and_container_is_bounded(
    monkeypatch, tmp_path, multiline
):
    root = tmp_path / "reports"
    stat = Path.stat

    def owner(path, *args, **kwargs):
        result = stat(path, *args, **kwargs)
        if path == root:
            values = list(result)
            values[4] = 0
            return os.stat_result(values)
        return result

    monkeypatch.setattr(Path, "stat", owner)
    monkeypatch.setattr(launcher, "REPORT_ROOT", root)
    monkeypatch.setattr(launcher.os, "geteuid", lambda: 0)
    environment = ["EXAMPLE=test-fixture" + ("\nSECOND=value" if multiline else "")]
    metadata = [
        {
            "State": {"Running": True},
            "Config": {"Env": environment},
            "Image": "sha256:reviewed-test-image",
        }
    ]
    monkeypatch.setattr(launcher.subprocess, "check_output", lambda *_: json.dumps(metadata))
    observed = []

    def run(command, **kwargs):
        if command[1] == "start":
            assert command == ["docker", "start", "--attach", launcher.CONTAINER]
            assert len(observed) == 1 and not observed[0].parent.exists()
            return SimpleNamespace(returncode=1)
        assert command[1] == "create" and kwargs["check"] is True
        path = Path(command[command.index("--env-file") + 1])
        observed.append(path)
        assert stat(path).st_mode & 0o777 == 0o600
        assert stat(path.parent).st_mode & 0o777 == 0o700
        assert path.read_text() == "\n".join(environment) + "\n"
        assert "--read-only" in command and "--cap-drop" in command
        assert command[command.index("--memory") + 1] == "2g"
        assert command[command.index("--cpus") + 1] == "0.5"
        assert "sha256:reviewed-test-image" in command
        assert all("test-fixture" not in part for part in command)
        return SimpleNamespace(returncode=0)

    mock = Mock(side_effect=run)
    monkeypatch.setattr(launcher.subprocess, "run", mock)
    if multiline:
        with pytest.raises(ValueError):
            launcher.main()
        mock.assert_not_called()
    else:
        assert launcher.main() == 1
        assert len(observed) == 1 and not observed[0].parent.exists()


def test_continuation_without_campaign_does_not_inspect_or_start_runtime(monkeypatch, tmp_path):
    root = tmp_path / "reports"
    root.mkdir(mode=0o700)
    real_stat = Path.stat

    def owner(path, *args, **kwargs):
        result = list(real_stat(path, *args, **kwargs))
        result[4] = 0
        return os.stat_result(result)

    monkeypatch.setattr(Path, "stat", owner)
    monkeypatch.setattr(launcher.os, "geteuid", lambda: 0)
    monkeypatch.setattr(launcher, "REPORT_ROOT", root)
    inspect = Mock()
    monkeypatch.setattr(launcher.subprocess, "check_output", inspect)
    assert launcher.main(["--continue-only"]) == 0
    inspect.assert_not_called()


def test_continuation_uses_separate_container_and_existing_lock_skips_launch(monkeypatch, tmp_path):
    root = tmp_path / "reports"
    root.mkdir(mode=0o700)
    identifier = "00000000-0000-0000-0000-000000000001"
    marker = root / "current.json"
    marker.write_text(json.dumps({"id": identifier}))
    marker.chmod(0o600)
    (root / identifier).mkdir(mode=0o700)
    real_stat = Path.stat

    def owner(path, *args, **kwargs):
        result = list(real_stat(path, *args, **kwargs))
        result[4] = 0
        return os.stat_result(result)

    monkeypatch.setattr(Path, "stat", owner)
    monkeypatch.setattr(launcher.os, "geteuid", lambda: 0)
    monkeypatch.setattr(launcher, "REPORT_ROOT", root)
    metadata = [{"State": {"Running": True}, "Config": {"Env": []}, "Image": "sha256:test"}]
    monkeypatch.setattr(launcher.subprocess, "check_output", lambda *_: json.dumps(metadata))
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(launcher.subprocess, "run", run)
    assert launcher.main(["--continue-only"]) == 0
    create, start = [call.args[0] for call in run.call_args_list]
    assert create[create.index("--name") + 1] == launcher.CONTAINER + "-continue"
    assert "--continue-only" in create
    assert start == ["docker", "start", "--attach", launcher.CONTAINER + "-continue"]
    run.reset_mock()
    with (root / "launcher.lock").open("w") as lock:
        launcher.fcntl.flock(lock.fileno(), launcher.fcntl.LOCK_EX | launcher.fcntl.LOCK_NB)
        assert launcher.main(["--continue-only"]) == 0
    run.assert_not_called()


def test_resume_context_expires_on_utc_week_boundary(monkeypatch, tmp_path):
    from datetime import datetime, timezone

    root = tmp_path / "reports"
    root.mkdir(mode=0o700)
    real_stat = Path.stat

    def owner(path, *args, **kwargs):
        result = list(real_stat(path, *args, **kwargs))
        result[4] = 0
        return os.stat_result(result)

    monkeypatch.setattr(Path, "stat", owner)
    monkeypatch.setattr(launcher.os, "geteuid", lambda: 0)
    monkeypatch.setattr(launcher, "REPORT_ROOT", root)
    metadata = [{"State": {"Running": True}, "Config": {"Env": []}, "Image": "sha256:test"}]
    monkeypatch.setattr(launcher.subprocess, "check_output", lambda *_: json.dumps(metadata))
    run = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(launcher.subprocess, "run", run)
    contexts = []
    for day in (3, 4, 10, 11):
        now = datetime(2026, 10, day, tzinfo=timezone.utc)
        monkeypatch.setattr(launcher, "datetime", SimpleNamespace(now=lambda _: now))
        launcher.main()
        command = run.call_args_list[-2].args[0]
        contexts.append(command[command.index("--resume-context") + 1])
    assert contexts[0] != contexts[1]
    assert contexts[1] == contexts[2]
    assert contexts[2] != contexts[3]
