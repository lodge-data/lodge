"""Read files the sandboxed shell wrote, from the host, without trusting them.

A shell command can write anything under its conversation directory,
including a symlink to a host file or a FIFO where the host expects its own
output file. Following such a link would hand the model a file the API
process can read; opening a FIFO would block the reading thread. Every path
component below the trusted root is therefore opened without following
links, and only regular files are read.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# O_NONBLOCK: opening a FIFO for reading must not wait for a writer.
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
# A link where a directory or file was expected fails with one of these.
_LINK_ERRNOS = frozenset({errno.ELOOP, errno.ENOTDIR, errno.EMLINK})


class UnsafeSandboxPath(OSError):
    """A sandbox path is a link or a non-regular file, so it was not read."""


def _open_parent(root: Path, relative: Path) -> int:
    """Return a directory fd for ``relative``'s parent, refusing links below ``root``."""

    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
    except OSError as exc:
        os.close(fd)
        if exc.errno in _LINK_ERRNOS:
            raise UnsafeSandboxPath(f"{relative} is not a plain directory path") from exc
        raise
    return fd


def open_regular_file(root: Path, relative: Path) -> int | None:
    """Open ``root / relative`` for reading; ``None`` when it does not exist.

    Raises :class:`UnsafeSandboxPath` when any component below ``root`` is a
    link or the target is not a regular file.
    """

    try:
        parent = _open_parent(root, relative)
    except FileNotFoundError:
        return None
    try:
        fd = os.open(relative.name, _FILE_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno in _LINK_ERRNOS:
            raise UnsafeSandboxPath(f"{relative} is a link") from exc
        raise
    finally:
        os.close(parent)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise UnsafeSandboxPath(f"{relative} is not a regular file")
    return fd


def regular_file_size(root: Path, relative: Path) -> int | None:
    """Size of a regular file at ``root / relative``; ``None`` for anything else."""

    try:
        parent = _open_parent(root, relative)
    except (FileNotFoundError, UnsafeSandboxPath):
        return None
    try:
        status = os.stat(relative.name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None
    finally:
        os.close(parent)
    return status.st_size if stat.S_ISREG(status.st_mode) else None


__all__ = ["UnsafeSandboxPath", "open_regular_file", "regular_file_size"]
