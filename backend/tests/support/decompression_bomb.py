"""A real gzip bomb served as raw compressed bytes, and a peak-memory probe.

A bomb test only proves something if the response reaches the code under test
still compressed: httpx must not have decoded it already. ``bomb_response``
streams the compressed bytes in network-sized chunks, so ``iter_bytes`` would
decode each one with no limit (the bug) and ``iter_raw`` sees them as sent.

The probe is ``tracemalloc``: zlib's output buffers are Python ``bytes``
objects, so an unbounded decode shows up in the traced peak.
"""

from __future__ import annotations

import contextlib
import functools
import tracemalloc
import zlib
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any, TypeVar

import httpx

#: Decoded size of the bomb. Its gzip form is about 64 KiB.
BOMB_DECODED_BYTES = 64 * 1024 * 1024
#: The traced peak a bounded read must stay under while reading the bomb.
PEAK_BUDGET_BYTES = 8 * 1024 * 1024
#: Chunk size the compressed bytes are served in, like a socket read.
_WIRE_CHUNK_BYTES = 64 * 1024

T = TypeVar("T")


@functools.cache
def gzip_bomb(prefix: bytes = b"") -> bytes:
    """``prefix`` and ``BOMB_DECODED_BYTES`` of zeros, gzip-compressed without holding them."""
    compressor = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)
    block = bytes(1024 * 1024)
    parts = [compressor.compress(prefix)]
    parts += [compressor.compress(block) for _ in range(BOMB_DECODED_BYTES // len(block))]
    parts.append(compressor.flush())
    return b"".join(parts)


def _wire_chunks(prefix: bytes) -> Iterator[bytes]:
    bomb = gzip_bomb(prefix)
    for start in range(0, len(bomb), _WIRE_CHUNK_BYTES):
        yield bomb[start : start + _WIRE_CHUNK_BYTES]


async def _async_wire_chunks(prefix: bytes) -> AsyncIterator[bytes]:
    for chunk in _wire_chunks(prefix):
        yield chunk


def bomb_response(
    request: httpx.Request,
    *,
    asynchronous: bool,
    headers: dict[str, str] | None = None,
    status_code: int = 200,
    prefix: bytes = b"",
) -> httpx.Response:
    """A streamed response whose body is the gzip bomb (after ``prefix``), not yet decoded."""
    gzip_bomb(prefix)  # built before any trace starts, so its buffers never count
    return httpx.Response(
        status_code,
        request=request,
        headers={"content-encoding": "gzip", **(headers or {})},
        content=_async_wire_chunks(prefix) if asynchronous else _wire_chunks(prefix),
    )


@contextlib.contextmanager
def _traced() -> Iterator[list[int]]:
    """Trace allocations inside the block; the yielded list holds the peak afterwards."""
    gzip_bomb()  # built outside the trace so its own buffers do not count
    peak: list[int] = []
    tracemalloc.start()
    try:
        yield peak
        peak.append(tracemalloc.get_traced_memory()[1])
    finally:
        tracemalloc.stop()


def traced_peak(action: Callable[[], T]) -> tuple[T | BaseException, int]:
    """Run ``action`` under tracemalloc; return its result or exception and the peak."""
    with _traced() as peak:
        try:
            outcome: Any = action()
        except Exception as error:  # noqa: BLE001 - the caller asserts on it
            outcome = error
    return outcome, peak[0]


async def async_traced_peak(action: Callable[[], Any]) -> tuple[Any, int]:
    """``traced_peak`` for a coroutine function."""
    with _traced() as peak:
        try:
            outcome: Any = await action()
        except Exception as error:  # noqa: BLE001 - the caller asserts on it
            outcome = error
    return outcome, peak[0]
