"""Durable filesystem allocation and expiry for agent conversations."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from backend.core.project_branches.namespace import (
    MAIN_BRANCH_NAMESPACE,
    current_project_branch_namespace,
)

SESSION_TTL_SECONDS = 24 * 60 * 60
SESSION_ROOT_ENV = "LODGE_AGENT_SESSION_ROOT"
_SESSION_SWEEP_INTERVAL_SECONDS = 10 * 60
_last_session_sweep: float | None = None


def session_root() -> Path:
    configured = os.environ.get(SESSION_ROOT_ENV, "").strip()
    root = Path(configured) if configured else Path(tempfile.gettempdir()) / "lodge_run_python"
    if not root.is_absolute():
        raise ValueError(f"{SESSION_ROOT_ENV} must be an absolute path")
    return root


def _session_dir(conversation_id: uuid.UUID) -> Path:
    root = session_root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    session_dir = root / str(conversation_id)
    session_dir.mkdir(mode=0o700, exist_ok=True)
    session_dir.touch()
    _cleanup_stale_sessions(root)
    return session_dir


def _validate_branch_namespace(branch_namespace: str) -> None:
    if branch_namespace != MAIN_BRANCH_NAMESPACE:
        try:
            uuid.UUID(branch_namespace)
        except ValueError as exc:
            raise ValueError(f"invalid project branch namespace: {branch_namespace!r}") from exc


def _copy_newer_file(source: str, destination: str) -> str:
    source_path = Path(source)
    destination_path = Path(destination)
    if (
        destination_path.is_file()
        and destination_path.stat().st_mtime_ns > source_path.stat().st_mtime_ns
    ):
        return str(destination_path)
    return shutil.copy2(source, destination)


def _adopt_legacy_branch_workdir(session_dir: Path, branch_namespace: str) -> None:
    """Fold the old branch-specific shell directory into the conversation workspace."""
    workdir = session_dir / "work"
    legacy_workdir = session_dir / "shell-branches" / branch_namespace / "work"
    if legacy_workdir.is_symlink():
        if legacy_workdir.resolve() != workdir.resolve():
            raise ValueError("invalid legacy shell workspace alias")
        return
    migration_workdir = legacy_workdir.with_name(".work-to-conversation")
    if migration_workdir.is_symlink():
        raise ValueError("invalid legacy shell migration workspace")
    if legacy_workdir.is_dir():
        try:
            legacy_workdir.rename(migration_workdir)
        except (FileExistsError, FileNotFoundError):
            # A concurrent worker either staged this directory or will retry it.
            pass
    if not legacy_workdir.exists():
        try:
            legacy_workdir.symlink_to(Path("../../work"), target_is_directory=True)
        except FileExistsError:
            # Another worker may have completed the same idempotent migration.
            pass
    if migration_workdir.is_dir():
        shutil.copytree(
            migration_workdir,
            workdir,
            copy_function=_copy_newer_file,
            dirs_exist_ok=True,
            symlinks=True,
        )
        shutil.rmtree(migration_workdir, ignore_errors=True)


def branch_session_workdir(conversation_id: uuid.UUID, branch_namespace: str) -> Path:
    """Return the conversation workspace and preserve legacy branch paths as aliases."""
    _validate_branch_namespace(branch_namespace)
    session_dir = _session_dir(conversation_id)
    workdir = session_dir / "work"
    if workdir.is_symlink():
        raise ValueError("invalid conversation workspace")
    workdir.mkdir(parents=True, exist_ok=True)
    branches_dir = session_dir / "shell-branches"
    if branches_dir.is_symlink():
        raise ValueError("invalid legacy shell workspace root")
    branches_dir.mkdir(exist_ok=True)
    branch_dir = branches_dir / branch_namespace
    if branch_dir.is_symlink():
        raise ValueError("invalid legacy shell branch workspace")
    branch_dir.mkdir(exist_ok=True)
    _adopt_legacy_branch_workdir(session_dir, branch_namespace)
    (workdir / "inputs").mkdir(parents=True, exist_ok=True)
    (workdir / "outputs").mkdir(parents=True, exist_ok=True)
    return workdir


def session_workdir(conversation_id: uuid.UUID) -> Path:
    """Return the durable workspace shared by every branch of a conversation."""
    return branch_session_workdir(conversation_id, current_project_branch_namespace())


def _cleanup_stale_sessions(root: Path) -> None:
    """Best-effort, process-throttled TTL sweep for abandoned sessions."""
    global _last_session_sweep
    now = time.monotonic()
    if (
        _last_session_sweep is not None
        and now - _last_session_sweep < _SESSION_SWEEP_INTERVAL_SECONDS
    ):
        return
    _last_session_sweep = now
    cutoff = time.time() - SESSION_TTL_SECONDS
    try:
        entries = root.iterdir()
        for entry in entries:
            try:
                if entry.is_dir() and entry.stat().st_mtime < cutoff:
                    shutil.rmtree(entry, ignore_errors=True)
                    # Provenance is deliberately outside the sandbox directory,
                    # but it shares the conversation session's lifecycle.
                    (root / f"{entry.name}.provenance.json").unlink(missing_ok=True)
            except OSError:
                continue
    except OSError:
        return


__all__ = [
    "SESSION_ROOT_ENV",
    "branch_session_workdir",
    "session_root",
    "session_workdir",
]
