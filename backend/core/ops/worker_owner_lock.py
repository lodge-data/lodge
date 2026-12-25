"""Host-local ownership locks for a supervised worker process tree."""

from __future__ import annotations

import fcntl
import os
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def holds_owner_lock(directory: str, token: str, fd: int) -> bool:
    """Refuse an identity unless this process holds the matching lock descriptor."""
    try:
        if str(uuid.UUID(token)) != token:
            return False
        held = os.fstat(fd)
        current = os.stat(Path(directory) / token, follow_symlinks=False)
        if not (
            stat.S_ISREG(held.st_mode)
            and held.st_nlink == 1
            and held.st_uid == os.geteuid()
            and (held.st_dev, held.st_ino) == (current.st_dev, current.st_ino)
        ):
            return False
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (ValueError, OSError):
        return False
    return True


@contextmanager
def create_owner_lock(directory: str) -> Iterator[tuple[str, int]]:
    """Hold an exclusive lock whose file descriptor the worker tree inherits."""
    token = str(uuid.uuid4())
    path = Path(directory) / token
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield token, fd
    finally:
        os.close(fd)


@contextmanager
def stopped_owner_lock(directory: str, token: str) -> Iterator[bool]:
    """Hold an existing owner's lock only if no owner process still holds it."""
    try:
        if str(uuid.UUID(token)) != token:
            yield False
            return
        path = Path(directory) / token
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except (ValueError, OSError):
        yield False
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held = os.fstat(fd)
            current = os.stat(path, follow_symlinks=False)
            stopped = (
                stat.S_ISREG(held.st_mode)
                and held.st_nlink == 1
                and held.st_uid == os.geteuid()
                and (held.st_dev, held.st_ino) == (current.st_dev, current.st_ino)
            )
        except OSError:
            stopped = False
        yield stopped
    finally:
        os.close(fd)
