"""Backup operations for the Lodge self-hosted deployment.

Backups are `pg_dump` custom-format dumps kept in the store selected by
`settings.backup_store`: a local directory (`settings.backup_dir`, default
`/backups`, a Docker named volume shared across api and worker containers),
an S3 bucket, or an Azure Blob container. The operator can take backups from
the admin UI or from the host-side `scripts/dr/backup.sh` wrapper.

Restoring is deliberately NOT exposed via the API. Restoring while the API
is running risks corruption (orphaned Redis state, half-processed pipeline
runs, stale ORM caches). Restore runs against a stopped container using
`scripts/dr/restore.sh`; see `docs/operations/operating.md`.
"""

from __future__ import annotations

import logging
import os
import subprocess  # nosec B404 -- pg_dump / pg_restore are trusted binaries in the image
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Callable, Iterator

from backend.config import settings
from backend.core.ops.backup.assets import (
    _PG_NULL,
    AssetExtractResult,
    _coerce_column_value,
    _parse_copy_block,
    extract_asset_from_backup,
    restore_asset_row,
)
from backend.core.ops.backup.dump_command import (
    assert_dump_role_reads_every_row as _assert_dump_role_reads_every_row,
)
from backend.core.ops.backup.dump_command import (
    build_pg_dump_command as _build_pg_dump_command,
)
from backend.core.ops.backup.store import (
    BACKUP_SUFFIX,
    AzureBackupStore,
    BackupInfo,
    BackupStorageError,
    LocalBackupStore,
    get_backup_store,
)
from backend.core.ops.backup.validation import validate_backup_filename

logger = logging.getLogger(__name__)

_FILENAME_PREFIX = "lodge-"
_validate_backup_filename = validate_backup_filename

__all__ = [
    "BACKUP_SUFFIX",
    "AssetExtractResult",
    "AzureBackupStore",
    "BackupInfo",
    "BackupStorageError",
    "BackupVerifyResult",
    "LocalBackupStore",
    "adopt_recorded_backups",
    "list_complete_backups",
    "sweep_stale_partials",
    "unverified_backup_filenames",
    "_PG_NULL",
    "_build_pg_dump_command",
    "_coerce_column_value",
    "_parse_copy_block",
    "_validate_backup_filename",
    "apply_retention",
    "create_backup",
    "delete_backup",
    "estimate_next_backup_bytes",
    "extract_asset_from_backup",
    "free_space_bytes",
    "get_backup_dir",
    "get_backup_path",
    "get_backup_store",
    "list_backups",
    "open_backup_stream",
    "reclaim_space_for_backup",
    "restore_asset_row",
    "save_uploaded_backup",
    "settings",
    "verify_backup",
    "verify_recent_backups",
]


def get_backup_dir() -> Path:
    """Return the backup directory, creating it if missing."""
    path = Path(settings.backup_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def list_backups() -> list[BackupInfo]:
    """List all snapshot backup files, newest first."""
    return get_backup_store().list()


def list_complete_backups() -> list[BackupInfo]:
    """Backups known to be whole, newest first.

    A local dump is complete only when the sidecar marker written by
    :func:`create_backup` is present and matches its size. Anything else in the
    directory (a leftover from a killed pre-marker run, a truncated file) is
    unverified and must never be used to size, retain, or restore from.
    """
    return get_backup_store().list_complete()


def unverified_backup_filenames() -> list[str]:
    """Local ``.dump`` files that carry no valid completeness marker."""
    store = get_backup_store()
    if not isinstance(store, LocalBackupStore):
        return []
    complete = {entry.filename for entry in store.list_complete()}
    return [entry.filename for entry in store.list() if entry.filename not in complete]


def adopt_recorded_backups(recorded_sizes: dict[str, set[int]]) -> list[str]:
    """Mark unverified dumps whose size matches a recorded successful backup.

    Dumps taken before completion markers existed have none, yet the audit log
    holds a success event with the exact byte size of every dump that finished.
    A partial can never match that size, so a name-and-size match is proof the
    file is whole. Returns the filenames adopted.
    """
    store = get_backup_store()
    if not isinstance(store, LocalBackupStore):
        return []
    adopted: list[str] = []
    for entry in store.list():
        if store.is_complete(entry.filename):
            continue
        if entry.size_bytes in recorded_sizes.get(entry.filename, set()):
            store.mark_complete(entry.filename, entry.size_bytes)
            adopted.append(entry.filename)
    return adopted


def sweep_stale_partials() -> list[str]:
    """Remove abandoned ``*.partial`` files left by killed dumps.

    Scheduled runs are serialized by the scheduler's row claim, but a manual
    admin backup can overlap one, so only partials untouched for longer than the
    dump timeout are removed: a live dump keeps modifying its file and is killed
    at the timeout, which makes an older partial dead. Never raises: failing to
    tidy must not stop a backup.
    """
    store = get_backup_store()
    if not isinstance(store, LocalBackupStore):
        return []
    try:
        removed = store.sweep_partials(min_age_seconds=settings.backup_timeout_seconds)
    except OSError:
        logger.exception("Could not sweep stale partial backups")
        return []
    if removed:
        logger.warning(
            "Removed %d abandoned partial backup file(s): %s", len(removed), ", ".join(removed)
        )
    return removed


def apply_retention(retention_count: int) -> list[str]:
    """Delete complete backups beyond the N most recent, return deleted filenames.

    ``retention_count`` must be >= 1. Only complete dumps count toward N, so
    leftovers can never push a good dump out of the window. Once the window is
    full, unverified files older than its oldest kept dump are deleted too:
    a newer set of N verified dumps already supersedes them. With fewer than N
    complete dumps nothing unverified is touched. Oldest files (by mtime) are
    deleted first. Failures on individual deletes are skipped so a single
    unreadable file can't block the entire purge.
    """
    if retention_count < 1:
        raise ValueError("retention_count must be >= 1")
    complete = list_complete_backups()  # already newest-first
    to_delete = list(complete[retention_count:])
    if len(complete) >= retention_count:
        cutoff = complete[retention_count - 1].created_at
        complete_names = {entry.filename for entry in complete}
        to_delete.extend(
            entry
            for entry in list_backups()
            if entry.filename not in complete_names and entry.created_at < cutoff
        )
    deleted: list[str] = []
    for entry in to_delete:
        try:
            delete_backup(entry.filename)
            deleted.append(entry.filename)
        except Exception:  # noqa: BLE001 -- best-effort, caller logs
            pass
    return deleted


#: Multiplier on the largest recent dump when estimating the next one's size.
#: Dumps grow with the database, and one that runs out of room part-way
#: through leaves a partial file that is worth nothing.
_HEADROOM_FACTOR = 1.25

#: Recent dumps to look at when sizing the next one. A single outlier (a
#: dump taken mid-import) should not set the estimate for every run after.
_HEADROOM_SAMPLE = 3

#: Never purge below this many backups to make room. Recovering from a bad
#: deploy means restoring a dump from before it, so one file is not enough.
_MIN_RETAINED_FOR_HEADROOM = 2


def free_space_bytes() -> int | None:
    """Bytes available where backups are written, or ``None`` if not local.

    A remote store has no local disk to run out of, and ``os.statvfs`` on a
    temporary directory would answer a question nobody asked.
    """
    store = get_backup_store()
    if not isinstance(store, LocalBackupStore):
        return None
    stat = os.statvfs(store.directory())
    return stat.f_bavail * stat.f_frsize


def estimate_next_backup_bytes() -> int:
    """Room the next dump is likely to need, or 0 when nothing is known yet.

    Sized from complete dumps only. A truncated leftover is far smaller than a
    real dump and would make the estimate, and so the reclaim, too small.
    """
    sizes = [entry.size_bytes for entry in list_complete_backups() if entry.size_bytes > 0]
    if not sizes:
        return 0
    return int(max(sizes[:_HEADROOM_SAMPLE]) * _HEADROOM_FACTOR)


def reclaim_space_for_backup(
    min_retained: int = _MIN_RETAINED_FOR_HEADROOM,
) -> list[str]:
    """Delete files until the next dump has room, least valuable first.

    ``pg_dump`` writes into the same directory the old dumps occupy, so once
    they fill the disk the backup fails with "No space left on device" -- and
    the retention purge never runs, because it is gated on the dump having
    succeeded. The system then stays wedged until someone clears space by
    hand, which is the one thing an unattended deployment cannot do.

    Making room first breaks that loop. Order of deletion:

    1. Unverified ``.dump`` files (no completion marker), oldest first. They are
       either truncated leftovers or pre-marker dumps with no audit record of
       finishing; neither is a backup anyone can rely on. Files modified within
       the dump timeout are skipped, in case something is still writing them.
    2. Complete dumps, oldest first, never below ``min_retained`` complete
       dumps. The newest complete dump is therefore never deleted.

    Only as many files as the estimate calls for are removed, so a deployment
    with ample disk deletes nothing here. Every deletion is logged with its
    reason. Returns the filenames deleted, for the caller to log.
    """
    if min_retained < 1:
        raise ValueError("min_retained must be >= 1")
    free = free_space_bytes()
    if free is None:
        return []
    needed = estimate_next_backup_bytes()
    if needed <= 0 or free >= needed:
        return []

    complete = list_complete_backups()  # newest first
    complete_names = {entry.filename for entry in complete}
    in_flight_cutoff = datetime.now(timezone.utc).timestamp() - settings.backup_timeout_seconds
    unverified = sorted(
        (
            entry
            for entry in list_backups()
            if entry.filename not in complete_names
            and entry.created_at.timestamp() <= in_flight_cutoff
        ),
        key=lambda entry: entry.created_at,
    )
    # Oldest complete first; the newest `min_retained` are never offered.
    removable_complete = list(reversed(complete[min_retained:]))
    plan = [(entry, "unverified") for entry in unverified] + [
        (entry, "complete, oldest") for entry in removable_complete
    ]

    deleted: list[str] = []
    for entry, reason in plan:
        if free >= needed:
            break
        try:
            delete_backup(entry.filename)
        except Exception:  # noqa: BLE001 -- best-effort, caller logs the result
            logger.exception("Could not delete %s while making room for a backup", entry.filename)
            continue
        logger.warning(
            "Deleted %s (%s, %d bytes) to make room for the next dump",
            entry.filename,
            reason,
            entry.size_bytes,
        )
        deleted.append(entry.filename)
        free += entry.size_bytes
    return deleted


def get_backup_path(filename: str) -> Path:
    """Return the absolute path for a backup filename after validation.

    Raises ValueError on invalid names and FileNotFoundError if the file
    does not exist. Callers must catch both and map to HTTP errors.
    """
    _validate_backup_filename(filename)
    store = get_backup_store()
    if not isinstance(store, LocalBackupStore):
        raise BackupStorageError(
            "Configured backup store is not local; use open_backup_path() for temporary access."
        )
    return store.path_for(filename)


def open_backup_stream(filename: str) -> Iterator[bytes]:
    """Stream a backup from the configured store in chunks.

    Raises ``FileNotFoundError`` before the first chunk when the backup does
    not exist. Dumps are tens of gigabytes, so a remote backup is never read
    into memory whole.
    """
    _validate_backup_filename(filename)
    return get_backup_store().open_stream(filename)


def delete_backup(filename: str) -> None:
    """Delete a backup file after validating the filename."""
    _validate_backup_filename(filename)
    get_backup_store().delete(filename)


def save_uploaded_backup(filename: str, contents: bytes) -> BackupInfo:
    """Save an uploaded backup file to the configured snapshot store."""
    _validate_backup_filename(filename)

    max_bytes = settings.max_backup_upload_bytes
    if len(contents) > max_bytes:
        raise ValueError(f"Backup file too large (max {max_bytes // 1024 // 1024} MiB)")

    return get_backup_store().save_bytes(filename, contents)


#: Ceiling on one ``pg_restore --list`` probe, including streaming a remote
#: dump's table of contents into it.
_VERIFY_TIMEOUT_SECONDS = 30


class _PgRestoreMissing(Exception):
    """The configured pg_restore binary does not exist.

    Kept distinct from ``FileNotFoundError``, which means the backup is missing.
    """


def _close_quietly(handle: IO[bytes] | None) -> None:
    if handle is None:
        return
    try:
        handle.close()
    except OSError:
        # Closing flushes; a pg_restore that already exited gives EPIPE.
        pass


@contextmanager
def _killed_after(proc: subprocess.Popen[bytes], seconds: float) -> Iterator[threading.Event]:
    """Kill ``proc`` if it outlives ``seconds``; always reap it on exit.

    Yields an event that is set when the deadline killed the process, so the
    caller can tell a timeout from an ordinary failure.
    """
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(seconds, _kill)
    timer.daemon = True
    timer.start()
    try:
        yield timed_out
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        proc.wait()


def _pg_restore_list_from_stream(chunks: Iterator[bytes]) -> subprocess.CompletedProcess[str]:
    """Run ``pg_restore --list`` on a dump fed through stdin.

    pg_restore exits once it has read the table of contents, which closes the
    pipe; the rest of the dump is never downloaded. Output goes to temporary
    files so a long listing cannot deadlock against the writer. Raises
    ``subprocess.TimeoutExpired`` after ``_VERIFY_TIMEOUT_SECONDS``.
    """
    argv = [settings.backup_pg_restore_bin, "--list"]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            proc = subprocess.Popen(  # nosec B603 -- argv as list, no shell
                argv, stdin=subprocess.PIPE, stdout=out, stderr=err
            )
        except FileNotFoundError as exc:
            raise _PgRestoreMissing from exc
        try:
            with _killed_after(proc, _VERIFY_TIMEOUT_SECONDS) as timed_out:
                try:
                    for chunk in chunks:
                        if proc.poll() is not None:
                            break
                        assert proc.stdin is not None  # noqa: S101 -- set by stdin=PIPE
                        proc.stdin.write(chunk)
                except BrokenPipeError:
                    # pg_restore stopped reading: it has the table of contents.
                    pass
                _close_quietly(proc.stdin)
                proc.wait()
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                close()
        if timed_out.is_set():
            raise subprocess.TimeoutExpired(argv, _VERIFY_TIMEOUT_SECONDS)
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(
            argv,
            proc.returncode,
            out.read().decode("utf-8", errors="replace"),
            err.read().decode("utf-8", errors="replace"),
        )


@dataclass(frozen=True)
class BackupVerifyResult:
    """Outcome of a pg_restore --list integrity probe on a dump file."""

    filename: str
    valid: bool
    object_count: int | None
    error: str | None
    verified_at: datetime


def verify_backup(filename: str) -> BackupVerifyResult:
    """Probe a dump file with ``pg_restore --list`` to confirm it is intact.

    ``pg_restore --list`` reads and validates the dump's custom-format Table
    of Contents — it does NOT connect to Postgres and does NOT restore any
    data.  A non-zero exit code means the file is corrupt or truncated.

    The object count is the number of lines emitted by ``--list``; a valid
    dump of even a minimal schema has at least 1 object (the database header
    ACL line), so ``object_count == 0`` after a successful run is suspicious
    and surfaced as ``valid=False``.

    Raises ``FileNotFoundError`` / ``ValueError`` (propagated from
    ``get_backup_path``) before running the subprocess so callers can map
    them to HTTP 404 / 400 without catching subprocess noise.
    """
    return _verify_backup(filename, progress_callback=None)


def _verify_backup(
    filename: str,
    *,
    progress_callback: Callable[[str, str, int | None, int | None], None] | None,
) -> BackupVerifyResult:
    _validate_backup_filename(filename)
    verified_at = datetime.now(timezone.utc)

    def _download_progress(current: int, total: int | None) -> None:
        if progress_callback is not None:
            progress_callback("download", f"Downloading {filename}", current, total)

    def _probe_progress() -> None:
        if progress_callback is not None:
            progress_callback(
                "pg_restore",
                f"Checking {filename} with pg_restore --list",
                None,
                None,
            )

    store = get_backup_store()
    try:
        if not isinstance(store, LocalBackupStore):
            # A remote dump can be larger than the free disk. pg_restore
            # --list reads only the archive header and table of contents, so
            # stream the object into its stdin and stop once it has what it needs.
            chunks = store.open_stream(filename)
            _probe_progress()
            result = _pg_restore_list_from_stream(chunks)
        else:
            with store.local_path(filename, progress_callback=_download_progress) as path:
                _probe_progress()
                try:
                    result = subprocess.run(  # nosec B603 -- argv as list, no shell
                        [settings.backup_pg_restore_bin, "--list", str(path)],
                        capture_output=True,
                        text=True,
                        timeout=_VERIFY_TIMEOUT_SECONDS,
                    )
                except FileNotFoundError as exc:
                    raise _PgRestoreMissing from exc
    except _PgRestoreMissing:
        return BackupVerifyResult(
            filename=filename,
            valid=False,
            object_count=None,
            error="pg_restore binary not found",
            verified_at=verified_at,
        )
    except subprocess.TimeoutExpired:
        return BackupVerifyResult(
            filename=filename,
            valid=False,
            object_count=None,
            error=f"pg_restore --list timed out after {_VERIFY_TIMEOUT_SECONDS}s",
            verified_at=verified_at,
        )

    if result.returncode != 0:
        # Sanitize: strip non-printable chars before surfacing in audit log or API
        # response. pg_restore may echo corrupt file content into stderr.
        raw_stderr = (result.stderr or "").strip()
        stderr = "".join(c for c in raw_stderr if c.isprintable())[:500]
        return BackupVerifyResult(
            filename=filename,
            valid=False,
            object_count=None,
            error=stderr or f"pg_restore exited with code {result.returncode}",
            verified_at=verified_at,
        )

    # Count non-comment, non-blank output lines — each is one backed-up object.
    lines = [
        ln for ln in (result.stdout or "").splitlines() if ln.strip() and not ln.startswith(";")
    ]
    object_count = len(lines)

    if object_count == 0:
        return BackupVerifyResult(
            filename=filename,
            valid=False,
            object_count=0,
            error="dump contains zero objects — file may be empty or corrupt",
            verified_at=verified_at,
        )

    return BackupVerifyResult(
        filename=filename,
        valid=True,
        object_count=object_count,
        error=None,
        verified_at=verified_at,
    )


def verify_recent_backups(
    count: int,
    *,
    progress_callback: Callable[[str, str, int | None, int | None], None] | None = None,
) -> list[BackupVerifyResult]:
    """Verify the most recent ``count`` backup files.

    Returns results in newest-first order.  Individual verification
    failures do not prevent later files from being checked.

    A file deleted between :func:`list_backups` and the :func:`verify_backup`
    call (e.g. by a concurrent retention purge) is reported as ``valid=False``
    with an explanatory error rather than propagating ``FileNotFoundError``.
    """
    if count < 1:
        raise ValueError("count must be >= 1")
    if progress_callback is not None:
        progress_callback("listing", "Listing recent backups", None, None)
    backups = list_backups()[:count]
    results: list[BackupVerifyResult] = []
    total_files = len(backups)
    if progress_callback is not None:
        progress_callback(
            "listed",
            f"Found {total_files} backup file{'' if total_files == 1 else 's'} to verify",
            0,
            total_files,
        )
    for index, b in enumerate(backups, start=1):
        if progress_callback is not None:
            progress_callback(
                "file",
                f"Verifying backup {index} of {total_files}: {b.filename}",
                index - 1,
                total_files,
            )
        try:
            if progress_callback is None:
                results.append(verify_backup(b.filename))
            else:
                results.append(_verify_backup(b.filename, progress_callback=progress_callback))
        except FileNotFoundError:
            results.append(
                BackupVerifyResult(
                    filename=b.filename,
                    valid=False,
                    object_count=None,
                    error="file removed during verification (concurrent retention purge?)",
                    verified_at=datetime.now(timezone.utc),
                )
            )
    if progress_callback is not None:
        progress_callback(
            "complete",
            f"Verified {len(results)} backup file{'' if len(results) == 1 else 's'}",
            len(results),
            total_files,
        )
    return results


def _redact_pg_dump_stderr(stderr: str, env: dict[str, str]) -> str:
    # stderr may contain the DB password if it's in the URL; strip it.
    # Avoid replacing the empty string, which inserts "***" between
    # every character and makes routine failures unreadable.
    password = env.get("PGPASSWORD")
    if password:
        stderr = stderr.replace(password, "***")
    return stderr.strip()


def _stream_backup_to_azure(store: AzureBackupStore, filename: str) -> BackupInfo:
    """Pipe ``pg_dump`` straight into staged Azure blocks; no local file.

    The block list is committed only after pg_dump exits 0 within
    ``backup_timeout_seconds``. A failure, timeout, upload error, or a killed
    worker leaves only uncommitted blocks, which never become a blob and
    which Azure discards on its own.
    """
    cmd, env = _build_pg_dump_command(None)
    with tempfile.TemporaryFile() as stderr_file:
        proc = subprocess.Popen(  # nosec B603 -- argv passed as list, no shell
            cmd, env=env, stdout=subprocess.PIPE, stderr=stderr_file
        )

        def _require_clean_exit() -> None:
            returncode = proc.wait()
            if timed_out.is_set():
                raise RuntimeError("pg_dump timed out")
            if returncode != 0:
                stderr_file.seek(0)
                stderr = stderr_file.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"pg_dump failed: {_redact_pg_dump_stderr(stderr, env)}")

        with _killed_after(proc, settings.backup_timeout_seconds) as timed_out:
            try:
                assert proc.stdout is not None  # noqa: S101 -- set by stdout=PIPE
                return store.save_stream(filename, proc.stdout, before_commit=_require_clean_exit)
            finally:
                # A pg_dump still writing dies on the closed pipe; the deadline
                # context then kills and reaps it regardless.
                _close_quietly(proc.stdout)


def create_backup() -> BackupInfo:
    """Run pg_dump and return metadata for the resulting file.

    Locally, ``pg_dump`` writes ``<name>.dump.partial`` and the file is renamed
    to its final name, with a completion marker, only after pg_dump exits 0.
    A killed process therefore leaves nothing under a final name; the partial
    is removed here on any failure and swept on the next run otherwise.

    The Azure store receives the dump through a pipe as staged blocks and
    commits them, with completeness metadata, only after pg_dump exits 0; see
    :func:`_stream_backup_to_azure`.

    Raises RuntimeError, before anything is read, if row-level security would
    hide rows from the dump role, and if pg_dump fails or times out. Any
    partial file is cleaned up before the exception propagates.
    """
    _assert_dump_role_reads_every_row()
    store = get_backup_store()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    filename = f"{_FILENAME_PREFIX}{timestamp}{BACKUP_SUFFIX}"

    if isinstance(store, AzureBackupStore):
        return _stream_backup_to_azure(store, filename)

    if isinstance(store, LocalBackupStore):
        sweep_stale_partials()
        output_path = store.partial_path_for(filename)
    else:
        tmp = tempfile.NamedTemporaryFile(suffix=BACKUP_SUFFIX, delete=False)
        tmp.close()
        output_path = Path(tmp.name)

    try:
        cmd, env = _build_pg_dump_command(output_path)
        try:
            subprocess.run(  # nosec B603 -- argv passed as list, no shell
                cmd,
                env=env,
                check=True,
                capture_output=True,
                text=True,
                timeout=settings.backup_timeout_seconds,
            )
        except subprocess.CalledProcessError as exc:
            stderr = _redact_pg_dump_stderr(exc.stderr or "", env)
            raise RuntimeError(f"pg_dump failed: {stderr}") from exc
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("pg_dump timed out") from exc

        if isinstance(store, LocalBackupStore):
            return store.publish_partial(filename)
        # S3 stages the whole dump in a temp file before uploading.
        return store.save_file(filename, output_path)
    finally:
        # Covers every exit: pg_dump failure, timeout, a missing binary, a
        # failed publish, or an interrupt. After a successful publish the
        # partial is gone already, so this is a no-op.
        output_path.unlink(missing_ok=True)
