"""Validation helpers for snapshot backup names."""

from __future__ import annotations

from backend.core.ops.backup.store import BACKUP_SUFFIX


def validate_backup_filename(filename: str) -> None:
    """Reject filenames that could path-traverse out of the backup store."""
    if not filename:
        raise ValueError("Backup filename cannot be empty")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise ValueError("Invalid backup filename")
    if not filename.endswith(BACKUP_SUFFIX):
        raise ValueError(f"Backup filenames must end with {BACKUP_SUFFIX}")
