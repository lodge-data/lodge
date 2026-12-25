"""Filesystem helpers for run directories."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from .logs import get_logger

log = get_logger(__name__)


def _make_owner_writable(path: Path) -> None:
    """Grant the owner rwx on every directory under `path` (links are not followed).

    A bundle may ship read-only directories; without this, deleting their
    contents would fail.
    """
    for dirpath, dirnames, _ in os.walk(path, followlinks=False):
        for name in [".", *dirnames]:
            target = os.path.join(dirpath, name)
            try:
                info = os.lstat(target)
                if stat.S_ISDIR(info.st_mode):
                    os.chmod(target, stat.S_IMODE(info.st_mode) | stat.S_IRWXU)
            except OSError as exc:
                log.warning("cannot adjust permissions on %s: %s", target, exc)


def remove_tree(path: Path) -> bool:
    """Delete `path` recursively; return False (after logging) if it could not be removed."""
    if not os.path.lexists(path):
        return True
    if path.is_symlink() or not path.is_dir():
        path.unlink()
        return True
    try:
        shutil.rmtree(path)
        return True
    except OSError:
        _make_owner_writable(path)
    try:
        shutil.rmtree(path)
    except OSError as exc:
        log.error("cannot remove %s: %s", path, exc)
        return False
    return True


def fresh_directory(path: Path) -> None:
    """Create `path` empty and owner-only, replacing anything already there."""
    if not remove_tree(path):
        raise OSError(f"cannot clear existing directory {path}")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.mkdir(mode=0o700)


def check_bundle_disk(archive_size: int, extracted_size: int | None, archive_path: Path) -> None:
    """Refuse a run whose bundle cannot fit before downloading it.

    The archive and its extracted tree exist together until extraction finishes. A partial
    archive left by an earlier attempt resumes, so its bytes are already on disk. When Lodge
    does not report the expanded size, only the archive is checked.
    """
    from .errors import PreparationError

    have = archive_path.stat().st_size if archive_path.exists() else 0
    needed = max(0, archive_size - have) + (extracted_size or 0)
    free = shutil.disk_usage(archive_path.parent).free
    if needed > free:
        raise PreparationError(
            f"not enough disk for the model bundle: it needs {needed} more bytes under "
            f"{archive_path.parent}, and {free} are free"
        )
