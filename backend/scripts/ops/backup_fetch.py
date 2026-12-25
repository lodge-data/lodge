"""List snapshot backups, or copy one out of the configured backup store.

Runs inside any Lodge container that carries the backup settings, using the
same store and credentials as the scheduled backup (for ``azure``, the VM's
managed identity). Restore itself stays an operator step; see
``docs/operations/operating.md``.

    # newest first, with completeness
    python -m backend.scripts.ops.backup_fetch --list

    # copy to a file (refused when it would not fit on that disk)
    python -m backend.scripts.ops.backup_fetch lodge-20261011-030000.dump --output /restore/x.dump

    # stream to stdout, e.g. straight into pg_restore
    python -m backend.scripts.ops.backup_fetch lodge-20261011-030000.dump --output - | pg_restore ...

Exit codes:
    0 - success
    1 - usage error, unknown or incomplete backup, or a short copy
    2 - backup storage unavailable, or not enough disk space for --output
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import IO

from backend.core.ops.backup import BackupInfo, BackupStorageError, get_backup_store
from backend.core.ops.backup.store import ensure_room_for_download
from backend.core.ops.backup.validation import validate_backup_filename


def _print_listing() -> int:
    store = get_backup_store()
    complete = {entry.filename for entry in store.list_complete()}
    for entry in store.list():
        state = "complete" if entry.filename in complete else "unverified"
        print(f"{entry.filename}\t{entry.size_bytes}\t{entry.created_at.isoformat()}\t{state}")
    return 0


def _complete_entry(filename: str) -> BackupInfo | None:
    for entry in get_backup_store().list_complete():
        if entry.filename == filename:
            return entry
    return None


def _pump(filename: str, sink: IO[bytes]) -> int:
    written = 0
    for chunk in get_backup_store().open_stream(filename):
        sink.write(chunk)
        written += len(chunk)
    sink.flush()
    return written


def _check_size(filename: str, written: int, expected: int) -> int:
    if written == expected:
        return 0
    print(f"error: copied {written} bytes of {filename}, expected {expected}", file=sys.stderr)
    return 1


def _copy_to_file(filename: str, entry: BackupInfo, output: Path) -> int:
    ensure_room_for_download(output.parent, entry.size_bytes, filename)
    partial = output.with_name(output.name + ".partial")
    try:
        # Owner-only: a dump holds every tenant's data.
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            written = _pump(filename, handle)
            os.fsync(handle.fileno())
        status = _check_size(filename, written, entry.size_bytes)
        if status == 0:
            os.replace(partial, output)
            print(f"{filename}\t{written}\t{output}", file=sys.stderr)
        return status
    finally:
        partial.unlink(missing_ok=True)


def _copy_to_stdout(filename: str, entry: BackupInfo) -> int:
    return _check_size(filename, _pump(filename, sys.stdout.buffer), entry.size_bytes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="List snapshot backups, or copy one out of the configured backup store."
    )
    parser.add_argument("filename", nargs="?", help="backup to copy, e.g. lodge-<time>.dump")
    parser.add_argument("--output", help="destination file, or - for stdout")
    parser.add_argument("--list", action="store_true", help="list backups and exit")
    args = parser.parse_args(argv)

    try:
        if args.list:
            return _print_listing()
        if not args.filename or not args.output:
            parser.print_usage(sys.stderr)
            return 1
        try:
            validate_backup_filename(args.filename)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        entry = _complete_entry(args.filename)
        if entry is None:
            print(f"error: no complete backup named {args.filename}", file=sys.stderr)
            return 1
        if args.output == "-":
            return _copy_to_stdout(args.filename, entry)
        return _copy_to_file(args.filename, entry, Path(args.output))
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except BackupStorageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
