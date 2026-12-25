"""Dedicated sandbox-runner daemon for authored Python jobs.

The api and worker containers submit staged job directories over a Unix
domain socket. This service has no Lodge secrets and no Docker network; it
only receives a command, wraps it with the local OS sandbox launcher, and
returns stdout/stderr/exit status.
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import select
import signal
import socketserver
import stat
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

from backend.core.sandbox import os_launch
from backend.core.sandbox.process_control import (
    SandboxExecutionCancelled,
    run_cancellable_subprocess,
)

logger = logging.getLogger(__name__)

DEFAULT_SOCKET_PATH = "/run/lodge-sandbox/sandbox.sock"
DEFAULT_SOCKET_GID = "1000"
DEFAULT_SOCKET_MODE = "0660"
DEFAULT_JOBS_DIR = "/sandbox-jobs"
DEFAULT_JOBS_UID = "1000"
DEFAULT_JOBS_GID = "1000"
DEFAULT_JOBS_MODE = "0770"
SOCKET_GID_ENV = "LODGE_SANDBOX_RUNNER_SOCKET_GID"
SOCKET_MODE_ENV = "LODGE_SANDBOX_RUNNER_SOCKET_MODE"
JOBS_DIR_ENV = "LODGE_SANDBOX_RUNNER_JOBS_DIR"
JOBS_UID_ENV = "LODGE_SANDBOX_RUNNER_JOBS_UID"
JOBS_GID_ENV = "LODGE_SANDBOX_RUNNER_JOBS_GID"
JOBS_MODE_ENV = "LODGE_SANDBOX_RUNNER_JOBS_MODE"
MAX_REQUEST_BYTES = 8 * 1024 * 1024
DRAIN_SECONDS_ENV = "LODGE_SANDBOX_RUNNER_DRAIN_SECONDS"
# docker-compose.yml sets the env var explicitly, right next to the service's
# stop_grace_period, so the two numbers are tuned together (drain must finish
# before Docker escalates SIGTERM to SIGKILL). This is only the fallback.
DEFAULT_DRAIN_SECONDS = 280.0


class ActiveJobTracker:
    """Counts in-flight job requests so shutdown can drain them.

    A deploy replaces this container by starting the new runner (which takes
    over the socket path) and then SIGTERMing this one. The signal stops the
    accept loop; the tracker lets the process wait for jobs that were already
    running instead of killing them mid-write.
    """

    def __init__(self) -> None:
        self._count = 0
        self._cond = threading.Condition()

    def __enter__(self) -> "ActiveJobTracker":
        with self._cond:
            self._count += 1
        return self

    def __exit__(self, *exc_info: object) -> None:
        with self._cond:
            self._count -= 1
            self._cond.notify_all()

    @property
    def count(self) -> int:
        with self._cond:
            return self._count

    def wait_until_idle(self, timeout_seconds: float) -> int:
        """Block until no jobs are running; return how many remain."""
        with self._cond:
            self._cond.wait_for(lambda: self._count == 0, timeout=timeout_seconds)
            return self._count


ACTIVE_JOBS = ActiveJobTracker()


class SandboxRunnerHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            request = _read_request(self.request)
            if request.get("ping") is True:
                response: dict[str, Any] = {"ok": True}
            else:
                with ACTIVE_JOBS:
                    if "secure_execution" in request:
                        request = request["secure_execution"]
                        if (
                            not isinstance(request, dict)
                            or request.get("require_bwrap") is not True
                        ):
                            raise ValueError("secure execution requires filesystem isolation")
                    response = _run_request(request, peer=self.request)
        except Exception as exc:  # noqa: BLE001 - daemon returns structured failure
            logger.exception("sandbox runner request failed")
            response = {
                "returncode": 126,
                "stdout": "",
                "stderr": f"sandbox runner request failed: {exc}",
            }
        try:
            _write_response(self.request, response)
        except (BrokenPipeError, ConnectionResetError):
            logger.info("sandbox caller disconnected before its result")


class SandboxRunnerServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def _read_request(sock) -> dict[str, Any]:
    header = _recv_exact(sock, 8)
    length = int.from_bytes(header, "big")
    if length <= 0 or length > MAX_REQUEST_BYTES:
        raise ValueError("invalid sandbox runner request size")
    payload = json.loads(_recv_exact(sock, length).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("sandbox runner request must be an object")
    return payload


def _write_response(sock, payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload).encode("utf-8")
    sock.sendall(len(encoded).to_bytes(8, "big") + encoded)


def _recv_exact(sock, length: int) -> bytes:
    chunks: list[bytes] = []
    remaining = length
    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise OSError("socket closed while reading request")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _validated_tmp_dir(raw_tmp_dir: Any, *, writable_root: Path) -> Path | None:
    if raw_tmp_dir in (None, ""):
        return None
    if not isinstance(raw_tmp_dir, str):
        raise ValueError("tmp_dir must be a string path")
    tmp_dir = Path(raw_tmp_dir)
    if not tmp_dir.is_dir() or not tmp_dir.resolve().is_relative_to(writable_root.resolve()):
        raise ValueError("tmp_dir must be an existing directory inside writable_root")
    return tmp_dir


def _peer_gone(peer) -> bool:
    """The protocol permits one request, so readable input now means it ended."""
    try:
        readable, _, _ = select.select([peer], [], [], 0)
        return bool(readable)
    except (OSError, ValueError):
        return True


def _validated_job_paths(raw_writable_root: Any, raw_workdir: Any) -> tuple[Path, Path]:
    """Confine runner writable_root/workdir strictly to a real job tree inside jobs_dir."""
    if not isinstance(raw_writable_root, str) or not raw_writable_root.strip():
        raise ValueError("writable_root must be a non-empty path")
    if not isinstance(raw_workdir, str) or not raw_workdir.strip():
        raise ValueError("workdir must be a non-empty path")
    writable_root = Path(raw_writable_root)
    workdir = Path(raw_workdir)
    if writable_root.is_symlink() or workdir.is_symlink():
        raise ValueError("writable_root and workdir must not be symlinks")
    if not writable_root.is_dir() or not workdir.is_dir():
        raise ValueError("writable_root and workdir must be existing directories")
    jobs_dir = Path(os.environ.get(JOBS_DIR_ENV, DEFAULT_JOBS_DIR)).resolve()
    resolved_root = writable_root.resolve()
    resolved_workdir = workdir.resolve()
    if resolved_root == jobs_dir or not resolved_root.is_relative_to(jobs_dir):
        raise ValueError("writable_root must be a job directory inside jobs_dir")
    if not resolved_workdir.is_relative_to(resolved_root):
        raise ValueError("workdir must be inside writable_root")
    return resolved_root, resolved_workdir


def _run_request(payload: dict[str, Any], *, peer=None) -> dict[str, Any]:
    args = payload.get("args")
    env = payload.get("env")
    timeout = int(payload.get("timeout") or 0)
    cancel_token = str(payload.get("cancel_token") or "")
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        raise ValueError("args must be a list of strings")
    if not isinstance(env, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in env.items()
    ):
        raise ValueError("env must be a string map")
    if timeout <= 0:
        raise ValueError("timeout must be positive")
    try:
        parsed_cancel_token = uuid.UUID(hex=cancel_token)
    except ValueError as exc:
        raise ValueError("cancel_token must be a UUID hex value") from exc
    if parsed_cancel_token.hex != cancel_token:
        raise ValueError("cancel_token must use canonical UUID hex encoding")
    writable_root, workdir = _validated_job_paths(
        payload.get("writable_root"), payload.get("workdir")
    )
    tmp_dir = _validated_tmp_dir(payload.get("tmp_dir"), writable_root=writable_root)
    extra_binds = _validated_extra_binds(payload.get("extra_binds"))
    require_bwrap = payload.get("require_bwrap", False)
    if not isinstance(require_bwrap, bool):
        raise ValueError("require_bwrap must be a boolean")
    # Without this a secure job cannot even chdir into its own workdir.
    _grant_jobs_group_access(writable_root)
    command = os_launch.wrap_command(
        args,
        writable_root=writable_root,
        workdir=workdir,
        extra_binds=extra_binds,
        tmp_dir=tmp_dir,
        # The runner shares its jobs volume across executions, so even an
        # unbrokered job must not fall back to a shared filesystem.
        require_bwrap=require_bwrap,
        require_filesystem_isolation=True,
    )
    try:
        completed = run_cancellable_subprocess(
            command,
            cwd=str(workdir),
            timeout=timeout,
            env=env,
            cancel_requested=lambda: (
                (writable_root.parent / f".cancel-{cancel_token}").exists()
                or (peer is not None and _peer_gone(peer))
            ),
        )
    except SandboxExecutionCancelled:
        return {
            "cancelled": True,
            "returncode": 130,
            "stdout": "",
            "stderr": "sandbox execution cancelled",
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "timed_out": True,
            "returncode": 124,
            "stdout": exc.stdout or "",
            "stderr": exc.stderr or "",
        }
    finally:
        # The sandboxed job runs under the runner's (root) umask, so output
        # files such as ``manifest.json`` and ``error.json`` land as
        # ``0600 root:root``. The submitting api/worker container runs as a
        # non-root user and copies these back; without group access it hits
        # PermissionError and the operation fails with the real error hidden.
        _grant_jobs_group_access(writable_root)
    return {
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }


def _validated_extra_binds(raw: Any) -> list[Path]:
    """Allow only broker sockets at the shared jobs-volume root.

    The runner deliberately has no Lodge secrets. Accepting arbitrary
    bind paths from its caller would turn this field into a way to expose
    the runner container's filesystem to authored code.
    """
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError("extra_binds must be a list of paths")
    jobs_dir = Path(os.environ.get(JOBS_DIR_ENV, DEFAULT_JOBS_DIR)).resolve()
    validated: list[Path] = []
    for item in raw:
        path = Path(item)
        if (
            not path.is_absolute()
            or path.parent.resolve() != jobs_dir
            or not path.name.startswith("lge-")
            or path.suffix != ".sock"
        ):
            raise ValueError("extra binds must be egress sockets at the jobs root")
        try:
            mode = path.lstat().st_mode
        except OSError as exc:
            raise ValueError("extra bind socket does not exist") from exc
        if not stat.S_ISSOCK(mode):
            raise ValueError("extra bind must be a unix socket")
        validated.append(path)
    return validated


def _jobs_gid() -> int | None:
    return _nonnegative_int_from_env(JOBS_GID_ENV, DEFAULT_JOBS_GID)


def _grant_jobs_group_access(root: Path) -> None:
    """Give the shared jobs group read/write on a job tree.

    The submitter (non-root) stages each job as its own 0700 tree, and a
    secure job runs bwrap with ``--cap-drop ALL``, so the jailed root has no
    permission-check override: before the job, it can enter its own tree only
    through the jobs group it shares with the submitter. After the job, the
    submitter copies the root-written outputs back through the same group.

    Each path is changed through an ``O_NOFOLLOW`` descriptor, so a symlink
    in the tree is never followed, and paths that already carry the group are
    left alone. Best-effort: a failure must not mask the job result, so each
    path is handled independently.
    """
    gid = _jobs_gid()
    for path in itertools.chain([root], root.rglob("*")):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
        except OSError:
            continue  # a symlink (ELOOP), a socket, or a path that vanished
        try:
            info = os.fstat(fd)
            if gid is not None and info.st_gid != gid:
                os.fchown(fd, -1, gid)
            group_bits = 0o070 if stat.S_ISDIR(info.st_mode) else 0o060
            if info.st_mode & group_bits != group_bits:
                os.fchmod(fd, (info.st_mode & 0o7777) | group_bits)
        except OSError:
            continue
        finally:
            os.close(fd)


def _socket_mode_from_env() -> int:
    raw_mode = os.environ.get(SOCKET_MODE_ENV, DEFAULT_SOCKET_MODE).strip()
    try:
        mode = int(raw_mode, 8)
    except ValueError as exc:
        raise ValueError(f"{SOCKET_MODE_ENV} must be an octal file mode") from exc
    if mode < 0o600 or mode > 0o777:
        raise ValueError(f"{SOCKET_MODE_ENV} must be between 0600 and 0777")
    return mode


def _socket_gid_from_env() -> int | None:
    raw_gid = os.environ.get(SOCKET_GID_ENV, DEFAULT_SOCKET_GID).strip()
    if not raw_gid:
        return None
    try:
        gid = int(raw_gid)
    except ValueError as exc:
        raise ValueError(f"{SOCKET_GID_ENV} must be a numeric group id") from exc
    if gid < 0:
        raise ValueError(f"{SOCKET_GID_ENV} must be non-negative")
    return gid


def _nonnegative_int_from_env(env_name: str, default: str) -> int | None:
    raw_value = os.environ.get(env_name, default).strip()
    if not raw_value:
        return None
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be a numeric id") from exc
    if value < 0:
        raise ValueError(f"{env_name} must be non-negative")
    return value


def _jobs_mode_from_env() -> int:
    raw_mode = os.environ.get(JOBS_MODE_ENV, DEFAULT_JOBS_MODE).strip()
    try:
        mode = int(raw_mode, 8)
    except ValueError as exc:
        raise ValueError(f"{JOBS_MODE_ENV} must be an octal file mode") from exc
    if mode & 0o777 != mode or not mode & 0o200 or not mode & 0o020 or mode & 0o002:
        raise ValueError(
            f"{JOBS_MODE_ENV} must grant owner and group write access without world write access"
        )
    return mode


def _prepare_jobs_dir() -> None:
    jobs_dir = Path(os.environ.get(JOBS_DIR_ENV, DEFAULT_JOBS_DIR))
    if not jobs_dir.is_absolute():
        raise ValueError(f"{JOBS_DIR_ENV} must be an absolute path")
    jobs_dir.mkdir(parents=True, exist_ok=True)
    uid = _nonnegative_int_from_env(JOBS_UID_ENV, DEFAULT_JOBS_UID)
    gid = _jobs_gid()
    os.chown(jobs_dir, -1 if uid is None else uid, -1 if gid is None else gid)
    os.chmod(jobs_dir, _jobs_mode_from_env())


def _join_jobs_group() -> None:
    """Add the jobs gid to the runner's supplementary groups.

    A capability-dropped job inherits it, which is how it reaches its job tree
    (see ``_grant_jobs_group_access``) and its broker socket.
    """
    gid = _jobs_gid()
    if gid is None or os.geteuid() != 0:
        return
    os.setgroups(sorted({*os.getgroups(), gid}))


def _install_shutdown_signal_handlers(server: socketserver.BaseServer) -> None:
    """Stop the accept loop on SIGTERM/SIGINT without killing running jobs.

    ``server.shutdown()`` blocks until ``serve_forever`` exits, so calling it
    directly from the signal handler (which runs on the main thread — the same
    thread blocked inside ``serve_forever``) would deadlock. A helper thread
    breaks the cycle.
    """

    def _request_shutdown(signum: int, _frame: object) -> None:
        logger.info(
            "received signal %s; stopping accept loop and draining %d active job(s)",
            signum,
            ACTIVE_JOBS.count,
        )
        threading.Thread(
            target=server.shutdown, name="sandbox-runner-shutdown", daemon=True
        ).start()

    signal.signal(signal.SIGTERM, _request_shutdown)
    signal.signal(signal.SIGINT, _request_shutdown)


def main() -> None:
    logging.basicConfig(level=os.environ.get("LODGE_SANDBOX_LOG_LEVEL", "INFO"))
    _prepare_jobs_dir()
    _join_jobs_group()
    socket_path = Path(os.environ.get("LODGE_SANDBOX_RUNNER_SOCKET", DEFAULT_SOCKET_PATH))
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    socket_path.unlink(missing_ok=True)
    with SandboxRunnerServer(str(socket_path), SandboxRunnerHandler) as server:
        socket_gid = _socket_gid_from_env()
        if socket_gid is not None:
            os.chown(socket_path, -1, socket_gid)
        os.chmod(socket_path, _socket_mode_from_env())
        _install_shutdown_signal_handlers(server)
        logger.info("sandbox runner listening on %s", socket_path)
        server.serve_forever()
    # The ``with`` block closed the listener, so new connections are refused
    # (clients retry against the replacement runner, which owns the socket
    # path by now). Wait for jobs that were already running. Do NOT unlink the
    # socket path here: during a rolling deploy the replacement runner has
    # already bound a new socket at the same path, and unlinking would take
    # the live socket down with us.
    drain_seconds = float(os.environ.get(DRAIN_SECONDS_ENV) or DEFAULT_DRAIN_SECONDS)
    remaining = ACTIVE_JOBS.wait_until_idle(drain_seconds)
    if remaining:
        logger.warning(
            "exiting with %d sandbox job(s) still running after %.0fs drain",
            remaining,
            drain_seconds,
        )
    else:
        logger.info("sandbox runner drained; exiting")


if __name__ == "__main__":
    main()
