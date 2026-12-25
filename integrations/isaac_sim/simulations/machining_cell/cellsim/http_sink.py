"""Publish the twin's messages to Lodge's machine telemetry intake over HTTPS.

The body is NDJSON, one `{"topic", "payload"}` object per line, which is the shape the intake's
`/api/machine-intake/ingest` endpoint accepts (and the shape `--events-jsonl` writes). A request
carries at most 1000 lines and 4 MiB. A 429 or 503 answer is retried after its `Retry-After`.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable

from cellsim.events import Message

INGEST_PATH = "/api/machine-intake/ingest"
MAX_LINES = 1000
MAX_BYTES = 4 * 1024 * 1024
MAX_ATTEMPTS = 8
DEFAULT_RETRY_S = 5.0
MAX_RETRY_S = 300.0
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}

# (url, body, headers) -> (status, response headers, response body)
Transport = Callable[[str, bytes, dict[str, str]], tuple[int, dict[str, str], bytes]]


class IntakeError(RuntimeError):
    """The intake refused a batch for a reason retrying will not fix."""


@dataclass
class IntakeStats:
    requests: int = 0
    sent: int = 0
    throttled: int = 0
    outcomes: dict[str, int] = field(default_factory=dict)
    rejections: dict[str, int] = field(default_factory=dict)


def ingest_url(base_url: str) -> str:
    """The ingest endpoint for a base URL. Refuses to send a token over plain HTTP off-host."""
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"intake URL {base_url!r} must be an http(s) URL")
    if parsed.scheme == "http" and parsed.hostname not in _LOCAL_HOSTS:
        raise ValueError("the intake token is only sent over https (or to localhost)")
    return base_url.rstrip("/") + INGEST_PATH


def _urllib_transport(url: str, body: bytes, headers: dict[str, str]):
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 (scheme checked)
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


class HttpSink:
    """Buffer messages and POST them in batches. `close()` flushes the remainder."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        max_lines: int = MAX_LINES,
        max_bytes: int = MAX_BYTES,
        flush_interval_s: float = 2.0,
        transport: Transport = _urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not token.startswith("mti_"):
            raise ValueError("the intake token must be an mti_ source token")
        if not 0 < max_lines <= MAX_LINES or not 0 < max_bytes <= MAX_BYTES:
            raise ValueError("batch limits must be within 1000 lines and 4 MiB")
        self._url = ingest_url(base_url)
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-ndjson",
        }
        self._max_lines, self._max_bytes = max_lines, max_bytes
        self._flush_interval_s = flush_interval_s
        self._transport, self._sleep, self._clock = transport, sleep, clock
        self._lines: list[bytes] = []
        self._size = 0
        self._last_flush = clock()
        self.stats = IntakeStats()

    def __call__(self, msg: Message) -> None:
        line = json.dumps({"topic": msg.topic, "payload": msg.payload}, separators=(",", ":"))
        encoded = line.encode("utf-8") + b"\n"
        if len(encoded) > self._max_bytes:
            raise IntakeError(f"one message on {msg.topic} exceeds the request size limit")
        if self._lines and self._size + len(encoded) > self._max_bytes:
            self.flush()
        self._lines.append(encoded)
        self._size += len(encoded)
        if len(self._lines) >= self._max_lines:
            self.flush()
        elif self._clock() - self._last_flush >= self._flush_interval_s:
            self.flush()

    def flush(self) -> None:
        if not self._lines:
            return
        body = b"".join(self._lines)
        count = len(self._lines)
        self._send(body)
        self.stats.sent += count
        self._lines, self._size = [], 0
        self._last_flush = self._clock()

    def close(self) -> None:
        self.flush()
        print(f"machine intake: {self.stats}", file=sys.stderr)

    def _send(self, body: bytes) -> None:
        for _ in range(MAX_ATTEMPTS):
            self.stats.requests += 1
            status, headers, payload = self._transport(self._url, body, self._headers)
            if 200 <= status < 300:
                self._record(payload)
                return
            if status in (429, 503):
                self.stats.throttled += 1
                self._sleep(_retry_after(headers))
                continue
            detail = payload[:300].decode("utf-8", "replace")
            raise IntakeError(f"intake answered {status}: {detail}")
        raise IntakeError(f"intake still refusing the batch after {MAX_ATTEMPTS} attempts")

    def _record(self, payload: bytes) -> None:
        try:
            results = json.loads(payload).get("results", [])
        except (ValueError, AttributeError):
            return
        for item in results:
            outcome = str(item.get("status", "unknown"))
            self.stats.outcomes[outcome] = self.stats.outcomes.get(outcome, 0) + 1
            if outcome == "rejected":
                code = str(item.get("code", "unknown"))
                self.stats.rejections[code] = self.stats.rejections.get(code, 0) + 1


def _retry_after(headers: dict[str, str]) -> float:
    for name, value in headers.items():
        if name.lower() == "retry-after":
            try:
                return min(max(float(value), 0.0), MAX_RETRY_S)
            except ValueError:
                break
    return DEFAULT_RETRY_S
