"""Reserve an operator's GPU before claiming work on a shared host."""

from __future__ import annotations

import fcntl
import os
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from .config import HostConfig


class CapacityError(RuntimeError):
    """The host cannot safely establish GPU availability."""


def listener_pid(url: str) -> int | None:
    port = urlsplit(url).port
    if port is None:
        return None
    listeners = subprocess.run(
        ["ss", "-H", "-ltnp", f"sport = :{port}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=2,
    ).stdout
    pids = {int(value) for value in re.findall(r"pid=(\d+)", listeners)}
    return pids.pop() if len(pids) == 1 else None


def serving_gpu_available(url: str, lock_file: Path | None) -> bool:
    """Recognize the scorer's existing GPU reservation, never discount foreign work."""
    if lock_file is None:
        return False
    try:
        service_pid = listener_pid(url)
        if service_pid is None:
            return False
        info = lock_file.stat()
        locked = False
        for line in Path("/proc/locks").read_text().splitlines():
            parts = line.split()
            if len(parts) < 6 or parts[1:4] != ["FLOCK", "ADVISORY", "WRITE"]:
                continue
            major, minor, inode = parts[5].split(":")
            if (int(major, 16), int(minor, 16), int(inode)) == (
                os.major(info.st_dev),
                os.minor(info.st_dev),
                info.st_ino,
            ) and int(parts[4]) == service_pid:
                locked = True
        if not locked:
            return False
        processes = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            check=True,
            timeout=2,
        ).stdout
        for value in processes.splitlines():
            pid = int(value.strip())
            for _ in range(128):
                if pid == service_pid:
                    break
                if pid <= 1:
                    return False
                stat = Path(f"/proc/{pid}/stat").read_text()
                pid = int(stat.rsplit(")", 1)[1].split()[1])
            else:
                return False
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


@contextmanager
def reserve_capacity(config: HostConfig) -> Iterator[bool]:
    if config.gpu_lock_file is None:
        yield True
        return
    config.gpu_lock_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(config.gpu_lock_file, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        if config.min_free_gpu_memory_mib:
            try:
                result = subprocess.run(
                    ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=5,
                )
                free = [int(value.strip()) for value in result.stdout.splitlines() if value.strip()]
                if not free:
                    raise ValueError("no GPU memory report")
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                raise CapacityError(
                    "GPU availability could not be verified; no work claimed"
                ) from exc
            if min(free) < config.min_free_gpu_memory_mib:
                yield False
                return
        yield True
