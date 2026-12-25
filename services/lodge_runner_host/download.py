"""Resumable, streaming capability downloads verified by size and sha256."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from pathlib import Path

import httpx

from .client import LodgeClient, is_retryable_status
from .errors import DownloadError, ProtocolError
from .logs import get_logger, redact

log = get_logger(__name__)

_CONTENT_RANGE_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")
_HASH_CHUNK_BYTES = 1024 * 1024

ProgressCallback = Callable[[int, int], None]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def _truncate(path: Path) -> None:
    with path.open("wb"):
        pass


class _Restart(Exception):
    """Discard the partial file and fetch from byte 0."""


def _content_range_start(response: httpx.Response, expected_size: int) -> int:
    match = _CONTENT_RANGE_RE.match(response.headers.get("Content-Range", "").strip())
    if match is None:
        raise _Restart("206 response without a usable Content-Range")
    total = match.group(3)
    if total != "*" and int(total) != expected_size:
        raise DownloadError(
            f"server reports a total size of {total} bytes, expected {expected_size}"
        )
    return int(match.group(1))


def download(
    client: LodgeClient,
    url: str,
    dest: Path,
    *,
    expected_size: int,
    expected_sha256: str | None,
    chunk_bytes: int,
    label: str,
    should_abort: Callable[[], None],
    on_progress: ProgressCallback | None = None,
) -> None:
    """Fetch `url` into `dest`, resuming with Range requests across failures.

    `should_abort` raises to stop the transfer (cancel, lease loss, shutdown).
    Retries are bounded per stretch without progress; any attempt that writes new
    bytes resets the budget, so a large file over a flaky link still finishes.
    """
    try:
        client.capability_url(url)
    except ProtocolError as exc:
        raise DownloadError(f"invalid {label} URL: {exc}") from exc
    safe_url = redact(url)
    dest.touch(exist_ok=True)
    log.info("downloading %s from %s (%d bytes)", label, safe_url, expected_size)
    attempts = max(1, client.retry.attempts)
    failures = 0
    while True:
        should_abort()
        have = dest.stat().st_size
        if have > expected_size:
            log.warning("%s: partial file is larger than expected; restarting", label)
            _truncate(dest)
            have = 0
        if have == expected_size:
            break
        before = have
        failure: str
        try:
            _fetch_once(
                client, url, dest, have, expected_size, chunk_bytes, should_abort, on_progress
            )
            continue
        except _Restart as exc:
            failure = f"restarting from byte 0: {exc}"
            _truncate(dest)
        except httpx.TransportError as exc:
            failure = f"{type(exc).__name__}: {exc}"
        except _RetryableStatus as exc:
            failure = str(exc)
        except DownloadError as exc:
            raise DownloadError(f"{label}: {exc}") from exc
        after = dest.stat().st_size
        failures = 0 if after > before else failures + 1
        if failures >= attempts:
            raise DownloadError(
                f"download of {label} failed after {attempts} attempts without progress: "
                f"{redact(failure)}"
            )
        delay = client.backoff_delay(max(1, failures))
        log.warning(
            "download of %s interrupted at %d of %d bytes (%s); retrying in %.1fs",
            label,
            after,
            expected_size,
            redact(failure),
            delay,
        )
        client.wait_before_retry(delay, None)
    _verify(dest, label, expected_size, expected_sha256)


class _RetryableStatus(Exception):
    pass


def _fetch_once(
    client: LodgeClient,
    url: str,
    dest: Path,
    have: int,
    expected_size: int,
    chunk_bytes: int,
    should_abort: Callable[[], None],
    on_progress: ProgressCallback | None,
) -> None:
    with client.stream_capability(url, have) as response:
        status = response.status_code
        if is_retryable_status(status):
            raise _RetryableStatus(f"HTTP {status}")
        if status == 416:
            raise _Restart("server rejected the byte range")
        if status == 206:
            if have == 0:
                raise _Restart("server sent a partial response to a full request")
            start = _content_range_start(response, expected_size)
            if start != have:
                raise _Restart(f"server resumed at byte {start}, expected {have}")
            mode = "ab"
        elif status == 200:
            if have > 0:
                log.info("server ignored the Range request; restarting from byte 0")
            have = 0
            mode = "wb"
        else:
            raise DownloadError(f"download failed with HTTP {status}")
        written = have
        with dest.open(mode) as handle:
            for chunk in response.iter_raw(chunk_bytes):
                should_abort()
                written += len(chunk)
                if written > expected_size:
                    raise DownloadError(f"server sent more than the expected {expected_size} bytes")
                handle.write(chunk)
                if on_progress is not None:
                    on_progress(written, expected_size)
        if written != expected_size:
            raise httpx.ReadError(f"connection ended after {written} of {expected_size} bytes")


def _verify(dest: Path, label: str, expected_size: int, expected_sha256: str | None) -> None:
    size = dest.stat().st_size
    if size != expected_size:
        raise DownloadError(f"{label} size mismatch: expected {expected_size} bytes, got {size}")
    if expected_sha256 is None:
        log.info("%s: Lodge sent no sha256; verified size only (%d bytes)", label, size)
        return
    actual = sha256_file(dest)
    if actual != expected_sha256.lower():
        raise DownloadError(
            f"{label} sha256 mismatch: expected {expected_sha256.lower()}, got {actual}"
        )
    log.info("%s verified (%d bytes, sha256 %s)", label, size, actual)
