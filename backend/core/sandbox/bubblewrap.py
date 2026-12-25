"""Command construction for the Linux namespace sandbox tiers."""

from __future__ import annotations

import os
import sys
from pathlib import Path

SHARE_CONTAINER_NET_ENV = "LODGE_SANDBOX_SHARE_CONTAINER_NET"
_OPTIONAL_READONLY_PATHS = ("/sys", "/etc/ld.so.cache", "/etc/ssl", "/etc/nsswitch.conf")
_TOPLEVEL_SYSTEM_DIRS = ("bin", "sbin", "lib", "lib64")


def system_mount_args() -> list[str]:
    """Return read-only binds for the system tree and active Python runtime."""
    args = ["--ro-bind", "/usr", "/usr"]
    for name in _TOPLEVEL_SYSTEM_DIRS:
        path = "/" + name
        if os.path.islink(path):
            args += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            args += ["--ro-bind", path, path]
    for path in _OPTIONAL_READONLY_PATHS:
        args += ["--ro-bind-try", path, path]
    system_root = Path("/usr")
    runtimes = [Path(sys.prefix), Path(sys.base_prefix)]
    executable = Path(sys.executable)
    if executable.is_symlink():
        target = Path(os.readlink(executable))
        target = target if target.is_absolute() else executable.parent / target
        runtimes.append(target.parent.parent)
    for runtime in dict.fromkeys(runtimes):
        if runtime != system_root and system_root not in runtime.parents:
            args += ["--ro-bind", str(runtime), str(runtime)]
    return args


def bwrap_command(
    bwrap: str,
    args: list[str],
    *,
    writable_root: Path,
    workdir: Path,
    extra_binds: list[Path] | None = None,
    tmp_dir: Path | None = None,
    private_network: bool = False,
) -> list[str]:
    """Confine ``args`` with one writable root and an isolated ``/tmp``."""
    extra = extra_binds or []
    share_network = os.environ.get(SHARE_CONTAINER_NET_ENV, "").strip().lower()
    if share_network in {"1", "true", "yes"}:
        namespace_args = ["--unshare-ipc", "--unshare-pid", "--unshare-uts", "--unshare-cgroup"]
        if private_network:
            namespace_args.append("--unshare-net")
    else:
        namespace_args = ["--unshare-all"]
    tmp_args = ["--bind", str(tmp_dir), "/tmp"] if tmp_dir else ["--tmpfs", "/tmp"]
    return [
        bwrap,
        "--cap-drop",
        "ALL",
        *namespace_args,
        "--die-with-parent",
        "--new-session",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        *tmp_args,
        *system_mount_args(),
        "--bind",
        str(writable_root),
        str(writable_root),
        # Bind after isolated /tmp so a broker socket under host /tmp remains
        # reachable at the exact path handed to the sandbox.
        *[arg for path in extra for arg in ("--bind", str(path), str(path))],
        "--chdir",
        str(workdir),
        "--",
        *args,
    ]


def unshare_command(unshare: str, args: list[str]) -> list[str]:
    """Return the degraded, network-namespace-only wrapper."""
    return [unshare, "--map-root-user", "--net", "--", *args]


__all__ = ["SHARE_CONTAINER_NET_ENV", "bwrap_command", "system_mount_args", "unshare_command"]
