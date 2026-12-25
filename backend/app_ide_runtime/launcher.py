"""Construct and launch one networkless OpenVSCode process per session."""

from __future__ import annotations

import os
import resource
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO


@dataclass(frozen=True)
class RuntimeLimits:
    cpu_seconds: int = 4 * 60 * 60
    file_bytes: int = 512 * 1024 * 1024
    processes: int = 256
    open_files: int = 1024


SAFE_ENV = {
    "HOME": "/tmp/home",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "NODE_OPTIONS": "--max-old-space-size=512",
    "PATH": "/opt/openvscode-server:/usr/local/bin:/usr/bin:/bin",
    "SHELL": "/bin/sh",
    "TMPDIR": "/tmp",
    "XDG_CACHE_HOME": "/tmp/cache",
    "XDG_CONFIG_HOME": "/tmp/config",
    "XDG_DATA_HOME": "/tmp/data",
}

DISABLED_BUILTIN_EXTENSIONS = (
    "vscode.github",
    "vscode.github-authentication",
    "vscode.mermaid-chat-features",
    "vscode.microsoft-authentication",
    "vscode.simple-browser",
    "vscode.tunnel-forwarding",
)


PIDS_LIMIT_PATH = Path("/sys/fs/cgroup/pids.max")


def require_process_budget(limits: RuntimeLimits) -> None:
    """Require a finite container PID budget, independent of host UID accounting."""
    try:
        maximum = int(PIDS_LIMIT_PATH.read_text(encoding="ascii").strip())
    except (OSError, ValueError) as exc:
        raise RuntimeError("Editor requires a finite cgroup process limit") from exc
    if maximum <= 0 or maximum > limits.processes:
        raise RuntimeError(f"Editor cgroup process limit must be at most {limits.processes}")


def _apply_limits(limits: RuntimeLimits) -> None:
    values = (
        (resource.RLIMIT_CPU, limits.cpu_seconds),
        (resource.RLIMIT_FSIZE, limits.file_bytes),
        (resource.RLIMIT_NOFILE, limits.open_files),
    )
    for limit, value in values:
        resource.setrlimit(limit, (value, value))


def build_bwrap_command(
    *,
    executable_root: Path,
    source_root: Path,
    control_root: Path,
    session_id: str,
    server_base_path: str,
    limits: RuntimeLimits | None = None,
    bwrap: str = "/usr/bin/bwrap",
) -> list[str]:
    del limits  # Per-process limits are applied in the child; PID bounds use its cgroup.
    executable_root = executable_root.resolve(strict=True)
    source_root = source_root.resolve(strict=True)
    control_root = control_root.resolve(strict=True)
    state_root_path = control_root / "state"
    if state_root_path.is_symlink():
        raise ValueError("runtime state path must be a real directory")
    state_root = state_root_path.resolve(strict=True)
    if state_root.parent != control_root:
        raise ValueError("runtime state path escaped the control directory")
    if str(uuid.UUID(session_id)) != session_id:
        raise ValueError("session_id must be a canonical UUID")
    if not server_base_path.startswith("/sessions/") or not server_base_path.endswith("/ide"):
        raise ValueError("server_base_path must be a session-scoped IDE path")
    command = [
        bwrap,
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--unshare-cgroup-try",
        "--unshare-net",
        "--die-with-parent",
        "--new-session",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--chmod",
        "1777",
        "/tmp",
        "--dir",
        "/opt",
        "--dir",
        "/etc",
        "--dir",
        "/run",
        "--dir",
        "/tmp/home",
        "--dir",
        "/tmp/cache",
        "--dir",
        "/tmp/config",
        "--dir",
        "/tmp/data",
        "--bind",
        str(state_root / "home"),
        "/tmp/home",
        "--bind",
        str(state_root / "cache"),
        "/tmp/cache",
        "--bind",
        str(state_root / "config"),
        "/tmp/config",
        "--bind",
        str(state_root / "data"),
        "/tmp/data",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind-try",
        "/bin",
        "/bin",
        "--ro-bind-try",
        "/lib",
        "/lib",
        "--ro-bind-try",
        "/lib64",
        "/lib64",
        "--ro-bind-try",
        "/etc/ssl",
        "/etc/ssl",
        "--ro-bind",
        str(executable_root),
        "/opt/openvscode-server",
        "--bind",
        str(source_root),
        "/workspace",
        "--bind",
        str(control_root),
        "/run/lodge-app-ide",
        "--ro-bind",
        str(control_root / "connection-token"),
        "/run/lodge-app-ide/connection-token",
        "--chdir",
        "/workspace",
        "--setenv",
        "HOME",
        SAFE_ENV["HOME"],
        "--setenv",
        "PATH",
        SAFE_ENV["PATH"],
        "--setenv",
        "LODGE_APP_IDE_SESSION_ID",
        session_id,
        "--",
        "/usr/bin/setpriv",
        "--reuid=1000",
        "--regid=1000",
        "--clear-groups",
        "--bounding-set=-all",
        "--inh-caps=-all",
        "--ambient-caps=-all",
        "--no-new-privs",
        "/opt/openvscode-server/bin/openvscode-server",
        "--socket-path",
        "/run/lodge-app-ide/server.sock",
        "--connection-token-file",
        "/run/lodge-app-ide/connection-token",
        "--server-base-path",
        server_base_path,
        "--user-data-dir",
        "/tmp/data/user-data",
        "--extensions-dir",
        "/tmp/data/extensions",
        "--disable-telemetry",
        "--disable-update-check",
        "--disable-workspace-trust",
    ]
    for extension_id in DISABLED_BUILTIN_EXTENSIONS:
        command.extend(("--disable-extension", extension_id))
    command.extend(
        [
            "--default-folder",
            "/workspace",
        ]
    )
    return command


def launch_runtime(
    command: list[str],
    *,
    limits: RuntimeLimits | None = None,
    log_path: Path | None = None,
) -> subprocess.Popen[bytes]:
    if not command or Path(command[0]).name != "bwrap":
        raise ValueError("browser IDE runtime must be launched through bubblewrap")
    if shutil.which(command[0]) is None and not Path(command[0]).is_file():
        raise RuntimeError("bubblewrap is required for browser IDE isolation")
    effective_limits = limits or RuntimeLimits()
    require_process_budget(effective_limits)
    output: int | BinaryIO = subprocess.DEVNULL
    log_handle: BinaryIO | None = None
    if log_path is not None:
        parent_descriptor = os.open(
            log_path.parent,
            os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0),
        )
        try:
            try:
                os.unlink(log_path.name, dir_fd=parent_descriptor)
            except FileNotFoundError:
                pass
            descriptor = os.open(
                log_path.name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=parent_descriptor,
            )
        finally:
            os.close(parent_descriptor)
        log_handle = os.fdopen(descriptor, "wb")
        output = log_handle
    try:
        return subprocess.Popen(  # noqa: S603 - argv is constructed, never shell-interpolated
            command,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            env=dict(SAFE_ENV),
            close_fds=True,
            start_new_session=True,
            preexec_fn=lambda: _apply_limits(effective_limits),
        )
    finally:
        if log_handle is not None:
            log_handle.close()


__all__ = [
    "DISABLED_BUILTIN_EXTENSIONS",
    "RuntimeLimits",
    "SAFE_ENV",
    "build_bwrap_command",
    "launch_runtime",
]
