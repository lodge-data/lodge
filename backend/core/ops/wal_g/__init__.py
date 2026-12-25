"""WAL-G base-backup runner integration.

The PITR readiness detector reports whether the *cluster* was
configured for PITR. This module is the *trigger* for the operation
that anchors WAL — the periodic ``wal-g backup-push`` that creates a
base backup. WAL push happens
automatically via ``archive_command``; base backups need an external
caller, and historically operators run them via a host cron entry.
This module gives Lodge first-class control + tracking of those runs.

The wrapper makes three deliberate design choices:

1. **WAL-G runs as an external process.** WAL-G is a Go binary with
   a stable CLI; we shell out via ``subprocess`` rather than reach
   for a Python re-implementation. The api container is expected to
   carry the binary; if not, ``wal_g_status`` reports
   ``installed=False`` so operators see actionable guidance instead
   of a 500.

2. **Every run is recorded in ``walg_base_backups``.** The row is
   inserted up front with ``status='running'`` and updated on
   completion. If the api container dies mid-run, the row stays as
   ``running`` forever — that's intentional: a stale ``running`` row
   is a diagnostic signal, not a bug. The trigger endpoint refuses
   to start a new run while one is still ``running`` so operators
   notice the stuck row.

3. **No credentials in error messages.** WAL-G prints AWS keys, S3
   URLs, and full PGPASSWORD in stderr on misconfiguration. Anything
   we surface back through the API is run through ``_redact_stderr``
   before storage and display.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess  # nosec B404 -- wal-g is a trusted operator-installed binary
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

import backend.models.access.users as _user_model  # noqa: F401
from backend.core.ops.wal_g.environment import (
    DEFAULT_WALG_BINARY,
    MAX_ERROR_TEXT,
    PASSTHROUGH_ENV_PREFIXES,
    WALG_BINARY_ENV,
    binary,
    redact_stderr,
    walg_env,
)
from backend.models.operations.walg_base_backups import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_FAILURE,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    WalgBaseBackup,
)

logger = logging.getLogger(__name__)

_WALG_BINARY_ENV = WALG_BINARY_ENV
_DEFAULT_WALG_BINARY = DEFAULT_WALG_BINARY
_PASSTHROUGH_ENV_PREFIXES = PASSTHROUGH_ENV_PREFIXES
_MAX_ERROR_TEXT = MAX_ERROR_TEXT


# Default timeouts in seconds. backup-push on a multi-hundred-GB
# cluster can legitimately take an hour. backup-list is a metadata
# read and should be fast.
# 2 hours covers ~1 TB at typical S3 push rates. Larger clusters
# should run base-backups from a host cron via
# ``python -m backend.cli.walg_base_backup`` so an LB idle-timeout
# can't cut the request mid-push.
_BACKUP_PUSH_TIMEOUT_S = 2 * 60 * 60
_BACKUP_LIST_TIMEOUT_S = 60
_VERSION_TIMEOUT_S = 10

@dataclass(frozen=True)
class WalgStatus:
    installed: bool
    version: Optional[str]
    binary_path: Optional[str]
    archive_destination: Optional[str]  # mirrors L01's detection
    error: Optional[str]


@dataclass(frozen=True)
class WalgBaseBackupListing:
    """Output of ``wal-g backup-list --json``. Each element is a dict
    with at least ``backup_name``, ``time``, ``wal_file_name``."""

    backups: list[dict[str, object]]


@dataclass(frozen=True)
class BackupPushResult:
    success: bool
    backup_name: Optional[str]
    size_bytes: Optional[int]
    error: Optional[str]
    duration_seconds: float


# stderr redaction is shared with the L03 PITR drill verifier; the
# patterns and env-name scrub live in ``_text_redact``. Local
# wrapper preserves the historical name + max-bytes cap so existing
# call sites keep working.
def _redact_stderr(text: str) -> str:
    """Strip credentials out of WAL-G stderr before persistence."""
    return redact_stderr(text)


def _binary() -> str:
    return binary()


def _walg_env() -> dict[str, str]:
    """Return only the env vars wal-g and its cloud SDKs actually need.

    Reduces blast radius if wal-g ever logs its env on `--verbose` or
    crashes into a core dump — Lodge's own JWT signing key, database
    URL, etc. won't be in the subprocess's environment block at all.
    """
    return walg_env()


def get_status() -> WalgStatus:
    """Probe whether the wal-g binary is callable and report its
    version + archive destination. Used by the admin status endpoint.

    Never raises: a missing binary, a permission error, or a hung
    invocation are all reported as ``installed=False`` with an
    explanatory ``error``. The status endpoint is hit on every page
    render so it must be cheap and total.
    """
    binary = _binary()
    # L01's detection covers the env-var side of "where is WAL going";
    # mirror it here so the WAL-G page doesn't have to call two
    # endpoints. We import lazily to avoid a circular import.
    from backend.core.ops.pitr import _detect_archive_destination

    archive_destination = _detect_archive_destination()

    try:
        result = subprocess.run(  # nosec B603 -- argv as list, no shell
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=_VERSION_TIMEOUT_S,
            env=_walg_env(),
        )
    except FileNotFoundError:
        return WalgStatus(
            installed=False,
            version=None,
            binary_path=None,
            archive_destination=archive_destination,
            error=(
                f"wal-g binary {binary!r} not found in the api container PATH. "
                "Install wal-g (or set LODGE_WALG_BIN) — see "
                "docs/operations/operating.md for the recommended setup."
            ),
        )
    except subprocess.TimeoutExpired:
        return WalgStatus(
            installed=False,
            version=None,
            binary_path=None,
            archive_destination=archive_destination,
            error=f"wal-g --version timed out after {_VERSION_TIMEOUT_S}s.",
        )

    if result.returncode != 0:
        return WalgStatus(
            installed=False,
            version=None,
            binary_path=None,
            archive_destination=archive_destination,
            error=_redact_stderr(result.stderr or "").strip(),
        )

    # WAL-G prints "wal-g version v3.0.0 ..." or similar. Take the
    # first line; the rest is build metadata that bloats the JSON.
    version_line = (result.stdout or "").strip().splitlines()
    version = version_line[0] if version_line else None
    return WalgStatus(
        installed=True,
        version=version,
        binary_path=binary,
        archive_destination=archive_destination,
        error=None,
    )


def list_base_backups_remote() -> WalgBaseBackupListing:
    """Run ``wal-g backup-list --json`` and parse the output.

    This consults the WAL-G archive directly (S3 / GCS / etc.), so
    Lodge can show what *actually* exists out there alongside the
    DB-tracked history. Returns an empty list when wal-g is missing
    or the archive is empty — failures are logged but not raised.
    """
    binary = _binary()
    try:
        result = subprocess.run(  # nosec B603 -- argv as list, no shell
            [binary, "backup-list", "--json"],
            capture_output=True,
            text=True,
            timeout=_BACKUP_LIST_TIMEOUT_S,
            env=_walg_env(),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.warning("wal-g backup-list failed: %s", exc)
        return WalgBaseBackupListing(backups=[])

    if result.returncode != 0:
        logger.warning(
            "wal-g backup-list non-zero exit (%d): %s",
            result.returncode,
            _redact_stderr(result.stderr or "").strip(),
        )
        return WalgBaseBackupListing(backups=[])

    raw = (result.stdout or "").strip()
    if not raw:
        return WalgBaseBackupListing(backups=[])

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        logger.warning("wal-g backup-list emitted unparseable JSON: %s", exc)
        return WalgBaseBackupListing(backups=[])

    if not isinstance(parsed, list):
        logger.warning("wal-g backup-list returned non-array JSON")
        return WalgBaseBackupListing(backups=[])

    return WalgBaseBackupListing(backups=parsed)


def has_running_backup(session: Session) -> bool:
    """True if any base-backup row is still in ``status='running'``.

    The trigger endpoint uses this to refuse concurrent invocations.
    A stuck ``running`` row (from an api crash mid-push) needs
    operator attention before a new run is allowed — otherwise we'd
    paper over the crash. Operators clear it via
    ``DELETE /api/admin/dr/walg/base-backups/running``.
    """
    row = session.scalars(
        select(WalgBaseBackup).where(WalgBaseBackup.status == STATUS_RUNNING).limit(1)
    ).first()
    return row is not None


def clear_running_runs(session: Session) -> int:
    """Mark every stuck ``running`` row as failure with an explanatory
    error_text. Returns the count cleared. Used by the admin
    remediation endpoint after an api crash leaves the row stuck.

    Important: this does NOT abort an in-flight wal-g subprocess —
    it only clears the DB lock. If a subprocess is genuinely still
    running on this api container it will eventually finalize and
    *overwrite* the row when it completes. The row's ``error_text``
    documents that an operator forced the clear.
    """
    rows = session.scalars(
        select(WalgBaseBackup).where(WalgBaseBackup.status == STATUS_RUNNING)
    ).all()
    cleared = 0
    now = datetime.now(timezone.utc)
    for row in rows:
        row.status = STATUS_FAILURE
        row.finished_at = now
        row.error_text = (
            (row.error_text or "") + "\n[operator force-cleared after stuck 'running' status]"
        ).strip()
        session.add(row)
        cleared += 1
    if cleared:
        session.commit()
    return cleared


def _begin_run(
    session: Session,
    *,
    actor_user_id: Optional[uuid.UUID],
    source: str,
) -> WalgBaseBackup:
    """Insert a ``status='running'`` row and commit so it's durable
    even if the wal-g call hangs. Returns the saved row with id."""
    row = WalgBaseBackup(
        status=STATUS_RUNNING,
        started_at=datetime.now(timezone.utc),
        actor_user_id=actor_user_id,
        source=source,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _finalize_run(
    session: Session,
    row_id: uuid.UUID,
    *,
    success: bool,
    backup_name: Optional[str],
    size_bytes: Optional[int],
    error_text: Optional[str],
) -> None:
    """Update the run row with terminal state. Re-fetches the row by
    id so the caller doesn't have to keep the original instance
    attached across the long-running subprocess call."""
    row = session.get(WalgBaseBackup, row_id)
    if row is None:
        # Should never happen — the row was committed in _begin_run
        # before the subprocess was started. Log and bail rather than
        # crash the request.
        logger.error("walg base-backup row %s vanished before finalize", row_id)
        return
    row.status = STATUS_SUCCESS if success else STATUS_FAILURE
    row.finished_at = datetime.now(timezone.utc)
    row.backup_name = backup_name
    row.size_bytes = size_bytes
    row.error_text = error_text
    session.add(row)
    session.commit()


# WAL-G writes one structured line per backup-push describing the
# resulting backup name + size. Pattern is stable across recent
# versions: ``Wrote backup with name <name>`` and
# ``COMPLETED: Total uploaded: <N> bytes``. We parse stdout for both.
_BACKUP_NAME_RE = re.compile(r"backup with name\s+(\S+)", re.IGNORECASE)
_BACKUP_SIZE_RE = re.compile(r"Total uploaded:\s+(\d+)\s*bytes", re.IGNORECASE)


def _parse_push_output(stdout: str) -> tuple[Optional[str], Optional[int]]:
    name_match = _BACKUP_NAME_RE.search(stdout)
    size_match = _BACKUP_SIZE_RE.search(stdout)
    name = name_match.group(1) if name_match else None
    size: Optional[int] = None
    if size_match:
        try:
            size = int(size_match.group(1))
        except ValueError:
            size = None
    return name, size


def push_base_backup(
    session: Session,
    *,
    actor_user_id: Optional[uuid.UUID],
    source: str = SOURCE_MANUAL,
    pgdata_path: str = "/var/lib/postgresql/data",
) -> tuple[uuid.UUID, BackupPushResult]:
    """Run ``wal-g backup-push <pgdata>`` and record the outcome.

    Returns ``(row_id, result)``. The row is durable regardless of
    success — a failed run leaves a ``failure`` row with truncated
    stderr so an operator can debug post-hoc.

    The ``pgdata_path`` default matches the pgvector image's data
    directory. WAL-G also accepts the data path via ``WALG_PGHOST`` +
    replication credentials when running remotely; see
    docs/operating.md.
    """
    if source not in (SOURCE_MANUAL, SOURCE_SCHEDULED):
        raise ValueError(f"invalid source {source!r}")

    if has_running_backup(session):
        # We deliberately do not start a row here — we want the caller
        # (HTTP endpoint) to map this to 409 Conflict, not 500.
        raise RuntimeError(
            "another base-backup run is still in 'running' status; "
            "wait for it to finish or clear the stale row first"
        )

    binary = _binary()
    row = _begin_run(session, actor_user_id=actor_user_id, source=source)
    started = datetime.now(timezone.utc)

    try:
        result = subprocess.run(  # nosec B603 -- argv as list, no shell
            [binary, "backup-push", pgdata_path],
            capture_output=True,
            text=True,
            timeout=_BACKUP_PUSH_TIMEOUT_S,
            env=_walg_env(),
        )
    except FileNotFoundError as exc:
        _finalize_run(
            session,
            row.id,
            success=False,
            backup_name=None,
            size_bytes=None,
            error_text=f"wal-g binary not found: {exc}",
        )
        return row.id, BackupPushResult(
            success=False,
            backup_name=None,
            size_bytes=None,
            error="wal-g binary not found in PATH",
            duration_seconds=(datetime.now(timezone.utc) - started).total_seconds(),
        )
    except subprocess.TimeoutExpired:
        _finalize_run(
            session,
            row.id,
            success=False,
            backup_name=None,
            size_bytes=None,
            error_text=f"wal-g backup-push timed out after {_BACKUP_PUSH_TIMEOUT_S}s",
        )
        return row.id, BackupPushResult(
            success=False,
            backup_name=None,
            size_bytes=None,
            error=f"timed out after {_BACKUP_PUSH_TIMEOUT_S}s",
            duration_seconds=float(_BACKUP_PUSH_TIMEOUT_S),
        )

    duration = (datetime.now(timezone.utc) - started).total_seconds()

    if result.returncode != 0:
        error_text = _redact_stderr(result.stderr or "").strip()
        _finalize_run(
            session,
            row.id,
            success=False,
            backup_name=None,
            size_bytes=None,
            error_text=error_text or f"wal-g exit code {result.returncode}",
        )
        return row.id, BackupPushResult(
            success=False,
            backup_name=None,
            size_bytes=None,
            error=error_text or f"wal-g exit code {result.returncode}",
            duration_seconds=duration,
        )

    name, size = _parse_push_output(f"{result.stdout or ''}\n{result.stderr or ''}")
    _finalize_run(
        session,
        row.id,
        success=True,
        backup_name=name,
        size_bytes=size,
        error_text=None,
    )
    return row.id, BackupPushResult(
        success=True,
        backup_name=name,
        size_bytes=size,
        error=None,
        duration_seconds=duration,
    )


def list_recorded_runs(
    session: Session,
    *,
    limit: int = 50,
) -> list[WalgBaseBackup]:
    """Most-recent-first listing of tracked base-backup runs."""
    if limit < 1:
        raise ValueError("limit must be >= 1")
    return list(
        session.scalars(
            select(WalgBaseBackup)
            .order_by(WalgBaseBackup.started_at.desc())  # type: ignore[attr-defined]
            .limit(limit)
        ).all()
    )


__all__ = [
    "BackupPushResult",
    "WalgBaseBackupListing",
    "WalgStatus",
    "clear_running_runs",
    "get_status",
    "has_running_backup",
    "list_base_backups_remote",
    "list_recorded_runs",
    "push_base_backup",
]
