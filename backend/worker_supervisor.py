"""Start Dramatiq from the connection-budgeted Lodge worker settings.

This supervisor is PID 1 of every worker container and lives outside the
``backend.workers`` package on purpose: importing that package loads every
actor (about 5,000 modules, 370 MB resident), which the supervisor never uses
and which would sit in the container's memory charge beside the workers. Keep
its imports to ``backend.config`` and the standard library.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from types import FrameType
from typing import Any

from backend.config import settings

#: The pipe each booted Dramatiq worker process writes its PID to.
WORKER_STATUS_FD_ENV = "LODGE_WORKER_STATUS_FD"
#: Messages each worker process reserves per queue before a thread is free.
#: Dramatiq defaults to twice the thread count, so a busy process held up to
#: eight messages per queue that an idle process could not take. One keeps a
#: message waiting in Redis until a thread can start it. Dramatiq counts a
#: running message as reserved until it is acknowledged, so this also limits
#: each process to one running message per queue, whatever its thread count:
#: work a person waits on needs a queue without long jobs. The delay queue keeps
#: its default: a reserved delayed message only waits for its ETA, then moves.
WORKER_QUEUE_PREFETCH = 1


def worker_cli_arguments(*, program: str = "dramatiq") -> list[str]:
    """Build the one supported worker command line for this deployment."""

    arguments = [
        program,
        "backend.workers",
        "--processes",
        str(settings.worker_processes),
        "--threads",
        str(settings.worker_threads),
        "--fork-function",
        "backend.worker_metrics:serve_worker_metrics",
    ]
    queue_names = settings.worker_queue_names
    if queue_names:
        arguments.extend(("--queues", *queue_names))
    return arguments


def _signal_process_group(process_group_id: int, signum: int) -> bool:
    """Signal only the supervised Dramatiq process tree."""

    try:
        os.killpg(process_group_id, signum)
    except ProcessLookupError:
        return False
    return True


def _process_group_exists(process_group_id: int) -> bool:
    try:
        os.killpg(process_group_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Darwin reports EPERM for a group containing only unreaped zombies.
        # All live members of this private group run as the supervisor's user.
        if sys.platform == "darwin":
            return False
        raise
    return True


def _pid_is_alive(pid: int, pid_fd: int | None) -> bool:
    if pid_fd is not None:
        readable, _, _ = select.select([pid_fd], [], [], 0)
        return not readable
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _reap_adopted_descendants() -> None:
    """Reap any descendants adopted by PID 1 after the launcher exits."""

    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def _signal_launcher(child: subprocess.Popen[bytes], signum: int) -> None:
    """Ask Dramatiq to stop. It passes the signal on to its worker processes.

    Signalling the whole group gives each worker process the signal twice, and
    Dramatiq takes the second one as an order to quit at once: every running
    job would be killed instead of getting the shutdown grace.
    """
    if child.poll() is None:
        child.send_signal(signum)


def _wait_for_process_group_exit(
    child: subprocess.Popen[bytes],
    process_group_id: int,
    deadline: float,
) -> bool:
    """Poll the launcher and reap adopted descendants while its group exits."""

    while time.monotonic() < deadline:
        if child.poll() is not None:
            _reap_adopted_descendants()
        if not _process_group_exists(process_group_id):
            return True
        time.sleep(0.02)
    return not _process_group_exists(process_group_id)


def _terminate_process_group(
    child: subprocess.Popen[bytes],
    process_group_id: int,
    grace_seconds: float,
) -> bool:
    """Bound shutdown and reaping of the exact supervised process group."""

    forced = False
    if _process_group_exists(process_group_id):
        _signal_process_group(process_group_id, signal.SIGTERM)
        if not _wait_for_process_group_exit(
            child,
            process_group_id,
            time.monotonic() + grace_seconds,
        ):
            forced = True
            _signal_process_group(process_group_id, signal.SIGKILL)
            _wait_for_process_group_exit(
                child,
                process_group_id,
                time.monotonic() + min(1.0, grace_seconds),
            )
    if child.poll() is None:
        child.kill()
    try:
        child.wait(timeout=min(1.0, grace_seconds))
    except subprocess.TimeoutExpired:
        # PID 1 must not hang behind an uninterruptible launcher. Returning
        # lets the container runtime tear down the remaining PID namespace.
        forced = True
    _reap_adopted_descendants()
    return forced


def run_supervised(
    command: Sequence[str],
    *,
    shutdown_grace_seconds: float,
    expected_worker_processes: int,
    execution_owner: tuple[str, int] | None = None,
) -> int:
    """Run Dramatiq and tear down its group if any real WorkerProcess dies."""

    if expected_worker_processes < 1:
        raise ValueError("expected_worker_processes must be positive")
    child: subprocess.Popen[bytes] | None = None
    process_group_id: int | None = None
    pending_signal: int | None = None
    shutdown_deadline: float | None = None
    forced = False
    worker_failed = False
    startup_deadline = time.monotonic() + shutdown_grace_seconds
    worker_pids: dict[int, int | None] = {}
    status_read_fd, status_write_fd = os.pipe()
    os.set_blocking(status_read_fd, False)
    status_buffer = b""
    previous_handlers: dict[signal.Signals, Any] = {}

    def forward_signal(signum: int, _frame: FrameType | None) -> None:
        nonlocal forced, pending_signal, shutdown_deadline
        forwarded_signal = signal.SIGTERM if signum == signal.SIGHUP else signum
        if shutdown_deadline is None:
            shutdown_deadline = time.monotonic() + shutdown_grace_seconds
            pending_signal = forwarded_signal
            if child is not None:
                _signal_launcher(child, forwarded_signal)
            return
        forced = True
        if process_group_id is not None:
            _signal_process_group(process_group_id, signal.SIGKILL)

    handled_signals = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    for signum in handled_signals:
        previous_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, forward_signal)

    try:
        child_env = os.environ.copy()
        child_env[WORKER_STATUS_FD_ENV] = str(status_write_fd)
        child_env["dramatiq_queue_prefetch"] = str(WORKER_QUEUE_PREFETCH)
        child_env.pop("LODGE_VM_WORKER_EXECUTION", None)
        child_env.pop("LODGE_VM_WORKER_OWNER_FD", None)
        owner_fds: tuple[int, ...] = ()
        if execution_owner is not None:
            token, fd = execution_owner
            child_env["LODGE_VM_WORKER_EXECUTION"] = token
            child_env["LODGE_VM_WORKER_OWNER_FD"] = str(fd)
            owner_fds = (fd,)
        child = subprocess.Popen(  # noqa: S603
            list(command),
            env=child_env,
            pass_fds=(status_write_fd, *owner_fds),
            start_new_session=True,
        )
        os.close(status_write_fd)
        status_write_fd = -1
        process_group_id = child.pid
        if forced:
            _signal_process_group(process_group_id, signal.SIGKILL)
        elif pending_signal is not None:
            _signal_launcher(child, pending_signal)
        while child.poll() is None:
            try:
                status_buffer += os.read(status_read_fd, 4096)
            except BlockingIOError:
                pass
            while b"\n" in status_buffer:
                raw_pid, status_buffer = status_buffer.split(b"\n", 1)
                pid = int(raw_pid)
                if pid not in worker_pids:
                    pidfd_open = getattr(os, "pidfd_open", None)
                    try:
                        worker_pids[pid] = pidfd_open(pid) if pidfd_open is not None else None
                    except ProcessLookupError:
                        worker_pids[pid] = None
            reported_worker_died = bool(worker_pids) and any(
                not _pid_is_alive(pid, pid_fd) for pid, pid_fd in worker_pids.items()
            )
            worker_startup_expired = (
                len(worker_pids) < expected_worker_processes
                and time.monotonic() >= startup_deadline
            )
            if shutdown_deadline is None and (reported_worker_died or worker_startup_expired):
                worker_failed = True
                shutdown_deadline = time.monotonic() + shutdown_grace_seconds
                _signal_launcher(child, signal.SIGTERM)
            if shutdown_deadline is not None and time.monotonic() >= shutdown_deadline:
                forced = True
                _signal_process_group(process_group_id, signal.SIGKILL)
            try:
                child.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                continue

    finally:
        # Dramatiq has auxiliary fork processes (including Prometheus). A
        # leader exit does not prove those descendants exited, so clean the
        # exact child group before PID 1 returns and releases the container.
        if process_group_id is not None and child is not None:
            forced |= _terminate_process_group(
                child,
                process_group_id,
                min(5.0, shutdown_grace_seconds),
            )
        for pid_fd in worker_pids.values():
            if pid_fd is not None:
                os.close(pid_fd)
        os.close(status_read_fd)
        if status_write_fd >= 0:
            os.close(status_write_fd)
        for restore_signum, previous_handler in previous_handlers.items():
            signal.signal(restore_signum, previous_handler)

    if forced:
        print("Dramatiq process group exceeded its shutdown bound; killed", file=sys.stderr)
    if worker_failed:
        print(
            "Dramatiq workers failed to start or exited unexpectedly; stopped their process group",
            file=sys.stderr,
        )
        return 1
    return int(child.returncode or 0)


def main(argv: Sequence[str] | None = None) -> int:
    """Run supervised Dramatiq and reject arguments that bypass configuration."""

    extra = list(argv if argv is not None else sys.argv[1:])
    if extra:
        raise SystemExit(
            "backend.worker_supervisor accepts no arguments; configure concurrency and queues "
            "with LODGE_WORKER_* settings"
        )
    command = [sys.executable, "-m", *worker_cli_arguments()]
    if settings.worker_recovery_lock_dir and os.getpid() == 1 and sys.platform == "linux":
        from backend.core.ops.worker_owner_lock import create_owner_lock

        with create_owner_lock(settings.worker_recovery_lock_dir) as owner:
            return run_supervised(
                command,
                shutdown_grace_seconds=settings.worker_shutdown_grace_seconds,
                expected_worker_processes=settings.worker_processes,
                execution_owner=owner,
            )
    return run_supervised(
        command,
        shutdown_grace_seconds=settings.worker_shutdown_grace_seconds,
        expected_worker_processes=settings.worker_processes,
    )


if __name__ == "__main__":
    raise SystemExit(main())
