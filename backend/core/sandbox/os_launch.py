"""OS-level confinement for sandboxed Python subprocesses.

Three subsystems shell out to a short-lived Python runner that executes
agent- or operator-authored code: the ``run_python`` session tool, managed
pipeline functions, and data transforms. Each runner applies
in-process restrictions (jailed ``open``, import allowlist, blocked builtins),
but those are guardrails, not a boundary — authored code can reach the real
``os`` module via ``open.__globals__`` and bypass every one of them. The real
boundary is this launcher, which runs the runner inside an OS sandbox that
confines both the filesystem and the network.

Isolation ladder, strongest first:

1. **bubblewrap** (``bwrap``) — mount + user + pid + ipc + net namespaces. The
   child sees a read-only system tree, a caller-selected private ``/tmp``, and
   only the one writable root it was given. Even a full in-process escape cannot
   read host secrets, container-mounted credentials, or another job's working
   directory.
2. **unshare** (``--map-root-user --net``) — network namespace only. It does
   **not** isolate the filesystem and is usable on Linux only with the explicit
   unsandboxed override for unbrokered jobs in an externally isolated runtime.
3. **none** — refused on Linux unless ``LODGE_RUN_PYTHON_ALLOW_UNSANDBOXED=1``
   is set, which exists for deployments that confine at the container boundary
   (gVisor, Kata, a restrictive seccomp/AppArmor profile). Always allowed on
   non-Linux dev hosts for unbrokered jobs, where neither namespace tool exists.

Brokered jobs and every job in the shared runner always require bubblewrap.
Without an applicable explicit override, Linux jobs fail closed instead of
running authored code without filesystem isolation.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from backend.core.sandbox import bubblewrap as _bubblewrap
from backend.core.sandbox.process_control import (
    SandboxExecutionCancelled,
    mirror_cancel_event,
    run_cancellable_subprocess,
)

logger = logging.getLogger(__name__)
SHARE_CONTAINER_NET_ENV = _bubblewrap.SHARE_CONTAINER_NET_ENV
_bwrap_command = _bubblewrap.bwrap_command
_system_mount_args = _bubblewrap.system_mount_args
_unshare_command = _bubblewrap.unshare_command
ALLOW_UNSANDBOXED_ENV = "LODGE_RUN_PYTHON_ALLOW_UNSANDBOXED"
RUNNER_SOCKET_ENV = "LODGE_SANDBOX_RUNNER_SOCKET"
RUNNER_JOBS_DIR_ENV = "LODGE_SANDBOX_RUNNER_JOBS_DIR"
_PROBE_TIMEOUT_SECONDS = 15
_REMOTE_SANDBOX_EXIT = 126
_MAX_RUNNER_RESPONSE_BYTES = 8 * 1024 * 1024

_bwrap_ok: bool | None = None
_unshare_ok: bool | None = None
_logged_mode: str | None = None


class SandboxUnavailableError(RuntimeError):
    """Raised when no OS sandbox is available and unsandboxed runs are refused."""


def _is_linux() -> bool:
    return sys.platform.startswith("linux")


def _unsandboxed_allowed() -> bool:
    """Whether running without any OS sandbox is permitted.

    Always allowed off Linux (dev hosts have no namespaces). On Linux it
    requires an explicit operator opt-in, for deployments that confine these
    runners at the container boundary instead of in-process.
    """
    if not _is_linux():
        return True
    return os.environ.get(ALLOW_UNSANDBOXED_ENV, "").strip().lower() in {"1", "true", "yes"}


def _run_probe(command: list[str]) -> bool:
    """Run a throwaway namespace probe; True only on a clean exit."""
    try:
        completed = subprocess.run(  # noqa: S603 - args constructed, never shell-interpolated
            command,
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT_SECONDS,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    return completed.returncode == 0


def _probe_bwrap() -> bool:
    """Probe bubblewrap once, with the real mount template, caching the result.

    Validates that the host kernel grants the namespaces AND that the mount
    set can actually start the interpreter — so a layout quirk degrades to the
    unshare tier instead of breaking every run in production.
    """
    global _bwrap_ok
    if _bwrap_ok is not None:
        return _bwrap_ok
    bwrap = shutil.which("bwrap")
    if not bwrap or not _is_linux():
        _bwrap_ok = False
        return False
    probe_dir = Path(tempfile.mkdtemp(prefix="bwrap_probe_"))
    try:
        command = _bwrap_command(
            bwrap,
            [sys.executable, "-c", "import json"],
            writable_root=probe_dir,
            workdir=probe_dir,
        )
        _bwrap_ok = _run_probe(command)
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)
    return _bwrap_ok


def _probe_unshare() -> bool:
    """Probe ``unshare --map-root-user --net`` once, caching the result."""
    global _unshare_ok
    if _unshare_ok is not None:
        return _unshare_ok
    unshare = shutil.which("unshare")
    if not unshare or not _is_linux():
        _unshare_ok = False
        return False
    command = _unshare_command(unshare, [sys.executable, "-c", "import json"])
    _unshare_ok = _run_probe(command)
    return _unshare_ok


def resolve_isolation_mode() -> str:
    """Return the active isolation tier: ``"bwrap"``, ``"unshare"`` or ``"none"``.

    Raises :class:`SandboxUnavailableError` if Linux has no working namespace
    tool and unsandboxed execution has not been explicitly allowed.
    """
    if _is_linux():
        if _probe_bwrap():
            return "bwrap"
        if _probe_unshare():
            return "unshare"
    if _unsandboxed_allowed():
        return "none"
    raise SandboxUnavailableError(
        "an OS-level sandbox is required but neither bubblewrap nor unshare "
        "could create the required namespaces on this host. Install bubblewrap "
        "(or util-linux) and enable unprivileged user namespaces, or set "
        f"{ALLOW_UNSANDBOXED_ENV}=1 only if this deployment confines the process "
        "at the container boundary (gVisor, Kata, seccomp)."
    )


def _log_mode_once(mode: str) -> None:
    global _logged_mode
    if _logged_mode == mode:
        return
    _logged_mode = mode
    if mode == "bwrap":
        logger.info("sandbox launcher: bubblewrap (filesystem + network isolated)")
    elif mode == "unshare":
        logger.warning(
            "sandbox launcher: unshare network-only; filesystem is NOT isolated "
            "(bubblewrap unavailable). Install bubblewrap to confine filesystem "
            "reads of host secrets and other jobs."
        )
    else:
        logger.warning(
            "sandbox launcher: NONE. Authored code runs without OS isolation; "
            "relying on container-boundary confinement."
        )


def wrap_command(
    args: list[str],
    *,
    writable_root: Path,
    workdir: Path,
    extra_binds: list[Path] | None = None,
    tmp_dir: Path | None = None,
    require_bwrap: bool = False,
    require_filesystem_isolation: bool = False,
) -> list[str]:
    """Wrap runner ``args`` with the required OS isolation.

    ``writable_root`` is the only path made writable inside the sandbox (the
    runner, its inputs, and its outputs must all live under it). ``workdir``
    (inside ``writable_root``) is the directory the runner ``chdir``s into.
    Returns the command to execute. Raises :class:`SandboxUnavailableError`
    when no sandbox is available and unsandboxed runs are not explicitly
    permitted.
    """
    if tmp_dir is not None:
        tmp_dir = tmp_dir.resolve()
        writable_root = writable_root.resolve()
        if not tmp_dir.is_dir() or not tmp_dir.is_relative_to(writable_root):
            raise ValueError("tmp_dir must be an existing directory inside writable_root")
    mode = resolve_isolation_mode()
    _log_mode_once(mode)
    if mode != "bwrap" and (
        require_bwrap or require_filesystem_isolation or extra_binds or not _unsandboxed_allowed()
    ):
        raise SandboxUnavailableError("this job requires filesystem and network isolation")
    if mode == "bwrap":
        bwrap = shutil.which("bwrap")
        if bwrap is None:  # vanished between probe and use
            raise SandboxUnavailableError("bubblewrap is no longer on PATH")
        return _bwrap_command(
            bwrap,
            args,
            writable_root=writable_root,
            workdir=workdir,
            extra_binds=extra_binds,
            tmp_dir=tmp_dir,
            private_network=require_bwrap,
        )
    if mode == "unshare":
        unshare = shutil.which("unshare")
        if unshare is None:  # vanished between probe and use
            raise SandboxUnavailableError("unshare is no longer on PATH")
        return _unshare_command(unshare, args)
    return args


def run_sandboxed_subprocess(
    args: list[str],
    *,
    writable_root: Path,
    workdir: Path,
    env: dict[str, str],
    timeout: int,
    extra_binds: list[Path] | None = None,
    tmp_dir: Path | None = None,
    cancel_event: threading.Event | None = None,
    require_bwrap: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run ``args`` locally under namespaces or through the sandbox runner.

    The remote runner path is selected by ``LODGE_SANDBOX_RUNNER_SOCKET``. It
    copies the writable root into a shared jobs directory, rewrites command
    paths to that staged root, runs the job through the runner daemon, and
    copies outputs back to the caller's original root.
    """
    socket_path = os.environ.get(RUNNER_SOCKET_ENV, "").strip()
    if socket_path:
        return _run_remote_sandboxed_subprocess(
            socket_path=Path(socket_path),
            args=args,
            writable_root=writable_root,
            workdir=workdir,
            env=env,
            timeout=timeout,
            extra_binds=extra_binds,
            tmp_dir=tmp_dir,
            cancel_event=cancel_event,
            require_bwrap=require_bwrap,
        )
    command = wrap_command(
        args,
        writable_root=writable_root,
        workdir=workdir,
        extra_binds=extra_binds,
        tmp_dir=tmp_dir,
        require_bwrap=require_bwrap,
    )
    return run_cancellable_subprocess(
        command,
        # Run in the job dir so cwd-relative reads (the runner's staged
        # ``inputs/`` opened via ``open_input``) resolve. The bwrap tier sets
        # this inside the jail with ``--chdir``; the unshare and none tiers
        # don't reroot, so without this they would inherit the worker's cwd and
        # a staged-input open would miss with FileNotFoundError.
        cwd=str(workdir),
        timeout=timeout,
        env=env,
        cancel_event=cancel_event,
    )


def _run_remote_sandboxed_subprocess(
    *,
    socket_path: Path,
    args: list[str],
    writable_root: Path,
    workdir: Path,
    env: dict[str, str],
    timeout: int,
    extra_binds: list[Path] | None = None,
    tmp_dir: Path | None = None,
    cancel_event: threading.Event | None = None,
    require_bwrap: bool = False,
) -> subprocess.CompletedProcess[str]:
    jobs_root = Path(os.environ.get(RUNNER_JOBS_DIR_ENV, "/sandbox-jobs"))
    job_id = uuid.uuid4().hex
    job_dir = jobs_root / job_id
    remote_root = job_dir / "root"
    writable_root = writable_root.resolve()
    workdir = workdir.resolve()
    shutil.copytree(writable_root, remote_root, symlinks=True)
    remote_workdir = _rewrite_path(workdir, source_root=writable_root, remote_root=remote_root)
    remote_tmp_dir = (
        _rewrite_path(tmp_dir.resolve(), source_root=writable_root, remote_root=remote_root)
        if tmp_dir is not None
        else None
    )
    remote_args = [
        _rewrite_arg(arg, source_root=writable_root, remote_root=remote_root) for arg in args
    ]
    # Session runtimes expose generated CLIs and Python modules through PATH,
    # PYTHONPATH, HOME, and TMPDIR inside the writable root. The command argv
    # was already translated for the runner container, but leaving those env
    # values pointed at the API container made the staged runtime disappear.
    # A literal root substitution preserves non-path values and colon-delimited
    # path lists without guessing which environment keys are paths.
    remote_env = {
        key: value.replace(str(writable_root), str(remote_root)) for key, value in env.items()
    }
    request: dict[str, object] = {
        "args": remote_args,
        "env": remote_env,
        "writable_root": str(remote_root),
        "workdir": str(remote_workdir),
        "timeout": timeout,
        "extra_binds": [str(path) for path in (extra_binds or [])],
        "tmp_dir": str(remote_tmp_dir) if remote_tmp_dir is not None else None,
        "require_bwrap": require_bwrap,
    }
    cancel_token = uuid.uuid4().hex
    request["cancel_token"] = cancel_token
    try:
        with mirror_cancel_event(cancel_event, job_dir / f".cancel-{cancel_token}"):
            # An older runner must reject the envelope rather than silently
            # ignoring the new isolation requirement during rolling deploys.
            payload: dict[str, object] = {"secure_execution": request} if require_bwrap else request
            response = _send_runner_request(socket_path, payload, timeout=timeout + 5)
    except OSError as exc:
        logger.error("sandbox runner unavailable at %s: %s", socket_path, exc)
        return subprocess.CompletedProcess(
            args=args,
            returncode=_REMOTE_SANDBOX_EXIT,
            stdout="",
            stderr=("sandbox runner is unavailable; authored Python code was not executed"),
        )
    finally:
        if remote_root.exists():
            _copy_tree_contents(remote_root, writable_root)
        shutil.rmtree(job_dir, ignore_errors=True)
    if response.get("cancelled"):
        raise SandboxExecutionCancelled("sandbox execution cancelled")
    if response.get("timed_out"):
        raise subprocess.TimeoutExpired(cmd=args, timeout=timeout)
    returncode_value = response.get("returncode", _REMOTE_SANDBOX_EXIT)
    if not isinstance(returncode_value, int):
        returncode_value = _REMOTE_SANDBOX_EXIT
    return subprocess.CompletedProcess(
        args=args,
        returncode=returncode_value,
        stdout=str(response.get("stdout") or ""),
        stderr=str(response.get("stderr") or ""),
    )


def _rewrite_arg(arg: str, *, source_root: Path, remote_root: Path) -> str:
    path = Path(arg)
    if not path.is_absolute():
        return arg
    try:
        return str(_rewrite_path(path.resolve(), source_root=source_root, remote_root=remote_root))
    except (OSError, RuntimeError, ValueError):
        return arg


def _rewrite_path(path: Path, *, source_root: Path, remote_root: Path) -> Path:
    try:
        relative = path.relative_to(source_root)
    except ValueError:
        return path
    return remote_root / relative


def _copy_tree_contents(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if item.is_symlink():
            logger.warning("skipping sandbox output symlink during copy-back: %s", item)
            continue
        destination = target / item.name
        if item.is_dir():
            _copy_tree_contents(item, destination)
        else:
            # The runner normalizes job output perms, but stay resilient: a
            # single unreadable file must not abort copy-back of the rest (which
            # may include the manifest or the error detail we need to surface).
            try:
                shutil.copy2(item, destination)
            except OSError as exc:
                logger.warning("skipping unreadable sandbox output %s: %s", item, exc)


# A deploy replaces the runner container by starting the new one (which binds
# a fresh socket at the same path) before stopping the old one, so the gap
# where nothing is listening is normally sub-second; the window only needs to
# cover that instant plus modest jitter. Keeping it short also bounds the
# time a genuinely-down runner (crashed, misdeployed) blocks each caller
# before the structured "runner unavailable" failure. The retry covers only
# the connect phase — once a job has been submitted it is never resent,
# because the runner may already be executing it.
_RUNNER_CONNECT_RETRY_WINDOW_SECONDS = 5.0
_RUNNER_CONNECT_RETRY_DELAY_SECONDS = 0.25


def _connect_runner_socket(socket_path: Path, timeout: int) -> socket.socket:
    """Connect to the runner, retrying while the socket is being replaced.

    A failed ``connect`` leaves a socket object in an undefined state, so each
    attempt uses a fresh socket.
    """
    deadline = time.monotonic() + _RUNNER_CONNECT_RETRY_WINDOW_SECONDS
    while True:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(timeout)
        try:
            client.connect(str(socket_path))
            return client
        except (ConnectionRefusedError, FileNotFoundError):
            client.close()
            if time.monotonic() >= deadline:
                raise
            time.sleep(_RUNNER_CONNECT_RETRY_DELAY_SECONDS)
        except BaseException:
            client.close()
            raise


def _send_runner_request(
    socket_path: Path,
    payload: dict[str, object],
    *,
    timeout: int,
) -> dict[str, object]:
    encoded = json.dumps(payload).encode("utf-8")
    with _connect_runner_socket(socket_path, timeout) as client:
        client.sendall(len(encoded).to_bytes(8, "big") + encoded)
        header = _recv_exact(client, 8)
        length = int.from_bytes(header, "big")
        if length <= 0 or length > _MAX_RUNNER_RESPONSE_BYTES:
            raise OSError("sandbox runner returned an invalid response size")
        body = _recv_exact(client, length)
    decoded = json.loads(body.decode("utf-8"))
    if not isinstance(decoded, dict):
        raise OSError("sandbox runner returned a non-object response")
    return decoded


def _recv_exact(client: socket.socket, length: int) -> bytes:
    chunks: list[bytes] = []
    remaining = length
    while remaining:
        chunk = client.recv(remaining)
        if not chunk:
            raise OSError("sandbox runner closed the socket")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def reset_probe_cache_for_tests() -> None:
    """Clear cached probe results. Test-only; never called in production."""
    global _bwrap_ok, _unshare_ok, _logged_mode
    _bwrap_ok = None
    _unshare_ok = None
    _logged_mode = None
