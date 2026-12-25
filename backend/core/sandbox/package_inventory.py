"""Integrity checks for package environments copied out of a build sandbox."""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Callable
from pathlib import Path

MAX_FILES = 250_000
MAX_BYTES = 8 * 1024**3


def import_roots(packages: Path) -> list[str]:
    roots: set[str] = set()
    for entry in packages.iterdir():
        if entry.is_symlink():
            raise ValueError("package environments may not contain symbolic links")
        if entry.is_dir() and entry.name.isidentifier():
            roots.add(entry.name)
        elif entry.is_file():
            name = entry.name.split(".", 1)[0]
            if name.isidentifier() and entry.suffix in {".py", ".so", ".pyd"}:
                roots.add(name)
    return sorted(roots)


def inventory(
    root: Path, *, cancel_check: Callable[[], None] | None = None
) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    total_size = 0
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid package environment directory")
    for directory, subdirs, files in os.walk(root, followlinks=False):
        parent = Path(directory)
        for name in subdirs:
            path = parent / name
            if path.is_symlink():
                raise ValueError("package environments may not contain symbolic links")
        for name in files:
            path = parent / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("package environments may contain only regular files")
            total_size += info.st_size
            if len(result) >= MAX_FILES or total_size > MAX_BYTES:
                raise ValueError("package environment exceeds its file or size limit")
            with path.open("rb") as handle:
                checksum = hashlib.sha256()
                while chunk := handle.read(1024 * 1024):
                    if cancel_check:
                        cancel_check()
                    checksum.update(chunk)
                digest = checksum.hexdigest()
            result[str(path.relative_to(root))] = {
                "sha256": digest,
                "size": info.st_size,
                "executable": bool(info.st_mode & 0o111),
            }
    return result
