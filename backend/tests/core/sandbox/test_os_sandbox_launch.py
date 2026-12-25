"""Tests for the shared OS-sandbox launcher.

The actual namespace isolation only engages on Linux, so these pin the
*policy*: which tier is chosen, that the launcher fails closed when no
sandbox is available, and the exact command each tier builds. They run on
any platform by stubbing the probes and host-layout lookups.
"""

from __future__ import annotations

import socket
import tempfile
from pathlib import Path

import pytest

import backend.core.sandbox.os_launch as sl

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean_cache() -> None:
    sl.reset_probe_cache_for_tests()
    yield
    sl.reset_probe_cache_for_tests()


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    writable_root = tmp_path / "job"
    workdir = writable_root / "work"
    workdir.mkdir(parents=True)
    return writable_root, workdir


class TestResolveIsolationMode:
    def test_non_linux_is_unsandboxed_allowed(self, monkeypatch) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: False)
        assert sl.resolve_isolation_mode() == "none"

    def test_prefers_bwrap_when_it_probes_clean(self, monkeypatch) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: True)
        monkeypatch.setattr(sl, "_probe_bwrap", lambda: True)
        monkeypatch.setattr(sl, "_probe_unshare", lambda: True)
        assert sl.resolve_isolation_mode() == "bwrap"

    def test_falls_to_unshare_when_bwrap_unavailable(self, monkeypatch) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: True)
        monkeypatch.setattr(sl, "_probe_bwrap", lambda: False)
        monkeypatch.setattr(sl, "_probe_unshare", lambda: True)
        assert sl.resolve_isolation_mode() == "unshare"

    def test_fails_closed_when_no_namespace_tool_works(self, monkeypatch) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: True)
        monkeypatch.setattr(sl, "_probe_bwrap", lambda: False)
        monkeypatch.setattr(sl, "_probe_unshare", lambda: False)
        monkeypatch.delenv(sl.ALLOW_UNSANDBOXED_ENV, raising=False)
        with pytest.raises(sl.SandboxUnavailableError):
            sl.resolve_isolation_mode()

    def test_explicit_override_allows_unsandboxed_on_linux(self, monkeypatch) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: True)
        monkeypatch.setattr(sl, "_probe_bwrap", lambda: False)
        monkeypatch.setattr(sl, "_probe_unshare", lambda: False)
        monkeypatch.setenv(sl.ALLOW_UNSANDBOXED_ENV, "1")
        assert sl.resolve_isolation_mode() == "none"

    @pytest.mark.parametrize("value", ["0", "false", "no", ""])
    def test_override_must_be_truthy(self, monkeypatch, value: str) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: True)
        monkeypatch.setattr(sl, "_probe_bwrap", lambda: False)
        monkeypatch.setattr(sl, "_probe_unshare", lambda: False)
        monkeypatch.setenv(sl.ALLOW_UNSANDBOXED_ENV, value)
        with pytest.raises(sl.SandboxUnavailableError):
            sl.resolve_isolation_mode()


class TestWrapCommand:
    @pytest.mark.parametrize("mode", ["none", "unshare"])
    def test_required_filesystem_isolation_rejects_degraded_modes(self, monkeypatch, dirs, mode):
        writable_root, workdir = dirs
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: mode)
        with pytest.raises(sl.SandboxUnavailableError, match="filesystem and network isolation"):
            sl.wrap_command(
                ["python", "runner.py"],
                writable_root=writable_root,
                workdir=workdir,
                require_bwrap=True,
            )

    def test_none_mode_returns_args_unchanged(self, monkeypatch, dirs) -> None:
        monkeypatch.setenv(sl.ALLOW_UNSANDBOXED_ENV, "1")
        writable_root, workdir = dirs
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: "none")
        args = ["python", "runner.py", "--workdir", str(workdir)]
        assert sl.wrap_command(args, writable_root=writable_root, workdir=workdir) == args

    def test_unshare_mode_wraps_with_userns_and_net(self, monkeypatch, dirs) -> None:
        monkeypatch.setenv(sl.ALLOW_UNSANDBOXED_ENV, "1")
        writable_root, workdir = dirs
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: "unshare")
        monkeypatch.setattr(sl.shutil, "which", lambda _name: "/usr/bin/unshare")
        out = sl.wrap_command(["python", "x.py"], writable_root=writable_root, workdir=workdir)
        assert out[:4] == ["/usr/bin/unshare", "--map-root-user", "--net", "--"]
        assert out[4:] == ["python", "x.py"]

    def test_bwrap_mode_confines_only_the_writable_root(self, monkeypatch, dirs) -> None:
        writable_root, workdir = dirs
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: "bwrap")
        monkeypatch.setattr(sl.shutil, "which", lambda _name: "/usr/bin/bwrap")
        out = sl.wrap_command(["python", "x.py"], writable_root=writable_root, workdir=workdir)

        assert out[0] == "/usr/bin/bwrap"
        # All namespaces dropped, process dies with the parent.
        assert "--unshare-all" in out
        assert "--die-with-parent" in out
        # System tree is read-only; nothing else from / is exposed.
        assert "--ro-bind" in out and "/usr" in out
        assert "--tmpfs" in out and "/tmp" in out
        # The job's writable root is the single writable bind, and the runner
        # is chdir'd into the working directory.
        bind_i = out.index("--bind")
        assert out[bind_i + 1] == str(writable_root)
        assert out[bind_i + 2] == str(writable_root)
        chdir_i = out.index("--chdir")
        assert out[chdir_i + 1] == str(workdir)
        # The wrapped command follows the argument terminator.
        sep = out.index("--", chdir_i)
        assert out[sep + 1 :] == ["python", "x.py"]

    def test_bwrap_can_bind_job_scoped_persistent_tmp(self, monkeypatch, dirs) -> None:
        writable_root, workdir = dirs
        tmp_dir = workdir / ".tmp"
        tmp_dir.mkdir()
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: "bwrap")
        monkeypatch.setattr(sl.shutil, "which", lambda _name: "/usr/bin/bwrap")

        out = sl.wrap_command(
            ["python", "x.py"],
            writable_root=writable_root,
            workdir=workdir,
            tmp_dir=tmp_dir,
        )

        assert "--tmpfs" not in out
        bind = ["--bind", str(tmp_dir), "/tmp"]
        assert any(out[index : index + 3] == bind for index in range(len(out) - 2))

    def test_persistent_tmp_must_stay_inside_writable_root(
        self, monkeypatch, dirs, tmp_path
    ) -> None:
        writable_root, workdir = dirs
        outside = tmp_path / "other-tmp"
        outside.mkdir()
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: "bwrap")

        with pytest.raises(ValueError, match="inside writable_root"):
            sl.wrap_command(
                ["python", "x.py"],
                writable_root=writable_root,
                workdir=workdir,
                tmp_dir=outside,
            )

    def test_bwrap_can_share_container_network_for_no_network_runner(
        self, monkeypatch, dirs
    ) -> None:
        writable_root, workdir = dirs
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: "bwrap")
        monkeypatch.setattr(sl.shutil, "which", lambda _name: "/usr/bin/bwrap")
        monkeypatch.setenv(sl.SHARE_CONTAINER_NET_ENV, "1")
        out = sl.wrap_command(["python", "x.py"], writable_root=writable_root, workdir=workdir)

        assert "--unshare-all" not in out
        assert "--unshare-pid" in out
        assert "--unshare-ipc" in out
        assert "--unshare-uts" in out
        assert "--unshare-cgroup" in out

    def test_bwrap_falls_closed_if_binary_vanishes(self, monkeypatch, dirs) -> None:
        writable_root, workdir = dirs
        monkeypatch.setattr(sl, "resolve_isolation_mode", lambda: "bwrap")
        monkeypatch.setattr(sl.shutil, "which", lambda _name: None)
        with pytest.raises(sl.SandboxUnavailableError):
            sl.wrap_command(["python", "x.py"], writable_root=writable_root, workdir=workdir)


class TestSystemMountArgs:
    def test_usrmerged_layout_replicates_symlinks(self, monkeypatch) -> None:
        # Debian/usrmerge: /bin /sbin /lib /lib64 are symlinks into /usr.
        merged = {"/bin", "/sbin", "/lib", "/lib64"}
        monkeypatch.setattr(sl.os.path, "islink", lambda p: p in merged)
        monkeypatch.setattr(sl.os.path, "isdir", lambda _p: True)
        monkeypatch.setattr(sl.os, "readlink", lambda p: "usr" + str(p))
        args = sl._system_mount_args()
        assert args[:3] == ["--ro-bind", "/usr", "/usr"]
        assert "--symlink" in args
        si = args.index("--symlink")
        assert args[si + 1] == "usr/bin"
        assert args[si + 2] == "/bin"

    def test_non_merged_layout_binds_real_dirs(self, monkeypatch) -> None:
        monkeypatch.setattr(sl.os.path, "islink", lambda _p: False)
        monkeypatch.setattr(sl.os.path, "isdir", lambda p: p in {"/bin", "/lib"})
        args = sl._system_mount_args()
        # /bin and /lib exist as real dirs -> ro-bind; /sbin /lib64 absent -> skipped.
        joined = " ".join(args)
        assert "--ro-bind /bin /bin" in joined
        assert "--ro-bind /lib /lib" in joined
        assert "/sbin" not in args
        # Optional paths always use the -try variant.
        assert "--ro-bind-try" in args


class TestPythonRuntimeMounts:
    def test_system_python_needs_no_additional_mount(self, monkeypatch) -> None:
        monkeypatch.setattr(sl.sys, "prefix", "/usr/local")
        monkeypatch.setattr(sl.sys, "base_prefix", "/usr/local")
        monkeypatch.setattr(sl.sys, "executable", "/usr/local/bin/python")
        args = sl._system_mount_args()
        assert "/usr/local" not in args

    def test_virtualenv_is_mounted_read_only_without_its_home_parent(self, monkeypatch) -> None:
        runtime = "/home/operator/.lodge/backend-runtime/venv-123"
        base_runtime = "/home/operator/.local/share/uv/python/cpython-3.12"
        monkeypatch.setattr(sl.sys, "prefix", runtime)
        monkeypatch.setattr(sl.sys, "base_prefix", base_runtime)
        monkeypatch.setattr(sl.sys, "executable", f"{runtime}/bin/python")

        args = sl._system_mount_args()
        runtime_index = args.index(runtime)
        assert args[runtime_index - 1 : runtime_index + 2] == ["--ro-bind", runtime, runtime]
        base_index = args.index(base_runtime)
        assert args[base_index - 1 : base_index + 2] == [
            "--ro-bind",
            base_runtime,
            base_runtime,
        ]

    def test_absolute_executable_symlink_target_is_mounted(self, monkeypatch, tmp_path) -> None:
        runtime = tmp_path / "venv"
        runtime_bin = runtime / "bin"
        runtime_bin.mkdir(parents=True)
        alias_runtime = tmp_path / "uv" / "cpython-3.12"
        executable = runtime_bin / "python"
        executable.symlink_to(alias_runtime / "bin" / "python3.12")
        monkeypatch.setattr(sl.sys, "prefix", str(runtime))
        monkeypatch.setattr(sl.sys, "base_prefix", "/usr/local")
        monkeypatch.setattr(sl.sys, "executable", str(executable))

        args = sl._system_mount_args()
        alias_index = args.index(str(alias_runtime))
        assert args[alias_index - 1 : alias_index + 2] == [
            "--ro-bind",
            str(alias_runtime),
            str(alias_runtime),
        ]


class TestProbeCaching:
    def test_bwrap_probe_is_cached(self, monkeypatch) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: True)
        monkeypatch.setattr(sl.shutil, "which", lambda _name: "/usr/bin/bwrap")
        calls = {"n": 0}

        def fake_probe(_command: list[str]) -> bool:
            calls["n"] += 1
            return True

        monkeypatch.setattr(sl, "_run_probe", fake_probe)
        assert sl._probe_bwrap() is True
        assert sl._probe_bwrap() is True
        assert calls["n"] == 1

    def test_missing_binary_short_circuits_probe(self, monkeypatch) -> None:
        monkeypatch.setattr(sl, "_is_linux", lambda: True)
        monkeypatch.setattr(sl.shutil, "which", lambda _name: None)

        def boom(_command: list[str]) -> bool:  # pragma: no cover - must not run
            raise AssertionError("probe should not spawn when binary is absent")

        monkeypatch.setattr(sl, "_run_probe", boom)
        assert sl._probe_bwrap() is False
        assert sl._probe_unshare() is False


class TestRemoteRunner:
    def test_required_isolation_uses_a_fail_closed_protocol_envelope(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        workdir = tmp_path / "job" / "work"
        workdir.mkdir(parents=True)
        monkeypatch.setenv(sl.RUNNER_SOCKET_ENV, str(tmp_path / "sandbox.sock"))
        monkeypatch.setenv(sl.RUNNER_JOBS_DIR_ENV, str(tmp_path / "jobs"))

        def reject_old_runner(_socket_path: Path, payload: dict, *, timeout: int):
            assert set(payload) == {"secure_execution"}
            assert payload["secure_execution"]["require_bwrap"] is True
            # An older runner expects args at the top level and rejects this
            # request before it could execute without filesystem isolation.
            assert "args" not in payload
            return {"returncode": 126, "stdout": "", "stderr": "unsupported request"}

        monkeypatch.setattr(sl, "_send_runner_request", reject_old_runner)
        result = sl.run_sandboxed_subprocess(
            ["python", "runner.py"],
            writable_root=workdir.parent,
            workdir=workdir,
            env={},
            timeout=10,
            require_bwrap=True,
        )
        assert result.returncode == 126

    def test_remote_runner_stages_job_and_copies_outputs_back(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        writable_root = tmp_path / "local" / "job"
        workdir = writable_root / "work"
        workdir.mkdir(parents=True)
        source = workdir / "source.txt"
        source.write_text("input", encoding="utf-8")
        tmp_dir = workdir / ".tmp"
        tmp_dir.mkdir()
        jobs_dir = Path(tempfile.mkdtemp(prefix="lr"))
        socket_path = tmp_path / "sandbox.sock"
        egress_socket_path = jobs_dir / "lge-test.sock"
        egress_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        egress_socket.bind(str(egress_socket_path))
        monkeypatch.setenv(sl.RUNNER_SOCKET_ENV, str(socket_path))
        monkeypatch.setenv(sl.RUNNER_JOBS_DIR_ENV, str(jobs_dir))
        seen: dict[str, object] = {}

        def fake_send(_socket_path: Path, payload: dict[str, object], *, timeout: int):
            seen.update(payload)
            remote_workdir = Path(str(payload["workdir"]))
            assert remote_workdir != workdir
            assert (remote_workdir / "source.txt").read_text(encoding="utf-8") == "input"
            assert payload["extra_binds"] == [str(egress_socket_path)]
            assert payload["tmp_dir"] == str(remote_workdir / ".tmp")
            (remote_workdir / "output.txt").write_text("output", encoding="utf-8")
            return {"returncode": 0, "stdout": "ok", "stderr": ""}

        monkeypatch.setattr(sl, "_send_runner_request", fake_send)

        try:
            completed = sl.run_sandboxed_subprocess(
                ["python", str(workdir / "runner.py"), "--source", str(source)],
                writable_root=writable_root,
                workdir=workdir,
                env={"PATH": "/usr/bin"},
                timeout=12,
                extra_binds=[egress_socket_path],
                tmp_dir=tmp_dir,
            )
        finally:
            egress_socket.close()
            egress_socket_path.unlink(missing_ok=True)

        assert completed.returncode == 0
        assert completed.stdout == "ok"
        assert (workdir / "output.txt").read_text(encoding="utf-8") == "output"
        assert str(writable_root) not in " ".join(seen["args"])  # type: ignore[index]
        assert not jobs_dir.exists() or not any(jobs_dir.iterdir())
        jobs_dir.rmdir()

    def test_remote_runner_copy_back_does_not_follow_symlinks(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        writable_root = tmp_path / "local" / "job"
        workdir = writable_root / "work"
        workdir.mkdir(parents=True)
        outside_secret = tmp_path / "outside-secret.txt"
        outside_secret.write_text("secret", encoding="utf-8")
        jobs_dir = tmp_path / "remote"
        socket_path = tmp_path / "sandbox.sock"
        monkeypatch.setenv(sl.RUNNER_SOCKET_ENV, str(socket_path))
        monkeypatch.setenv(sl.RUNNER_JOBS_DIR_ENV, str(jobs_dir))

        def fake_send(_socket_path: Path, payload: dict[str, object], *, timeout: int):
            remote_workdir = Path(str(payload["workdir"]))
            (remote_workdir / "safe.txt").write_text("safe", encoding="utf-8")
            (remote_workdir / "leak.txt").symlink_to(outside_secret)
            return {"returncode": 0, "stdout": "ok", "stderr": ""}

        monkeypatch.setattr(sl, "_send_runner_request", fake_send)

        completed = sl.run_sandboxed_subprocess(
            ["python", str(workdir / "runner.py")],
            writable_root=writable_root,
            workdir=workdir,
            env={"PATH": "/usr/bin"},
            timeout=12,
        )

        assert completed.returncode == 0
        assert (workdir / "safe.txt").read_text(encoding="utf-8") == "safe"
        assert not (workdir / "leak.txt").exists()

    def test_remote_runner_copy_back_skips_unreadable_file(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        """An unreadable output file must not abort copy-back of the rest.

        The runner normalizes job-output perms, but if one file is still
        unreadable (e.g. an OS edge case) the manifest/other outputs must still
        come back rather than the whole pipeline failing with PermissionError.
        """
        writable_root = tmp_path / "local" / "job"
        workdir = writable_root / "work"
        workdir.mkdir(parents=True)
        socket_path = tmp_path / "sandbox.sock"
        monkeypatch.setenv(sl.RUNNER_SOCKET_ENV, str(socket_path))
        monkeypatch.setenv(sl.RUNNER_JOBS_DIR_ENV, str(tmp_path / "remote"))

        def fake_send(_socket_path: Path, payload: dict[str, object], *, timeout: int):
            remote_workdir = Path(str(payload["workdir"]))
            (remote_workdir / "manifest.json").write_text("ok", encoding="utf-8")
            blocked = remote_workdir / "error.json"
            blocked.write_text("secret", encoding="utf-8")
            sl.os.chmod(blocked, 0o000)
            return {"returncode": 0, "stdout": "ok", "stderr": ""}

        monkeypatch.setattr(sl, "_send_runner_request", fake_send)

        completed = sl.run_sandboxed_subprocess(
            ["python", str(workdir / "runner.py")],
            writable_root=writable_root,
            workdir=workdir,
            env={"PATH": "/usr/bin"},
            timeout=12,
        )

        assert completed.returncode == 0
        # The readable output copied back; the unreadable one was skipped, not fatal.
        assert (workdir / "manifest.json").read_text(encoding="utf-8") == "ok"

    def test_remote_runner_unavailable_fails_closed(self, monkeypatch, tmp_path: Path) -> None:
        writable_root = tmp_path / "job"
        workdir = writable_root / "work"
        workdir.mkdir(parents=True)
        monkeypatch.setenv(sl.RUNNER_SOCKET_ENV, str(tmp_path / "missing.sock"))
        monkeypatch.setenv(sl.RUNNER_JOBS_DIR_ENV, str(tmp_path / "jobs"))

        completed = sl.run_sandboxed_subprocess(
            ["python", str(workdir / "runner.py")],
            writable_root=writable_root,
            workdir=workdir,
            env={"PATH": "/usr/bin"},
            timeout=3,
        )

        assert completed.returncode == 126
        assert "sandbox runner is unavailable" in completed.stderr
