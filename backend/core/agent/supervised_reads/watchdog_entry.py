"""Supervise one reader and cancel its database sessions on deadline."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

_MAX_HEADER = 16 * 1024
_MAX_REQUEST = 2 * 1024 * 1024 + 16 * 1024 + 4


def _launch_reader() -> Any:
    return subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("reader_entry.py"))],
        stdin=subprocess.PIPE,
    )


def main(start_reader: Callable[[], Any] = _launch_reader) -> int:
    source = sys.stdin.buffer
    header_size = int.from_bytes(source.read(4), "big")
    if not 0 < header_size <= _MAX_HEADER:
        raise ValueError("Invalid reader watchdog request")
    header = json.loads(source.read(header_size))
    request = source.read(_MAX_REQUEST + 1)
    if len(request) > _MAX_REQUEST:
        raise ValueError("Reader watchdog request exceeds its byte budget")

    reader = start_reader()

    def send_request() -> None:
        try:
            assert reader.stdin is not None
            with reader.stdin:
                reader.stdin.write(request)
        except BrokenPipeError:
            pass

    threading.Thread(target=send_request, daemon=True).start()
    try:
        return reader.wait(timeout=header["timeout_seconds"])
    except subprocess.TimeoutExpired:
        reader.kill()
        reader.wait()
        cancel = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("cancel_entry.py"))],
            input=json.dumps(
                {
                    "database_url": header["database_url"],
                    "application_name": header["application_name"],
                }
            ).encode(),
            stdout=subprocess.PIPE,
            timeout=8,
            check=True,
        )
        if cancel.stdout != b"terminated":
            raise RuntimeError("Reader watchdog could not confirm database termination")
        return 124


if __name__ == "__main__":
    sys.exit(main())
