"""Pause cyclic garbage collection while a large acyclic structure is built.

Decoding a multi-million-object JSON payload makes CPython run repeated full
collections over an ever-growing, never-garbage heap, which can
take most of the decode time. Reference counting still frees everything immediately; only the
cycle detector is deferred, and it runs again as soon as the block exits.

The pause is process-wide and shared by concurrent blocks, so overlapping
requests could otherwise keep the collector off indefinitely under sustained
load while other requests create cyclic garbage. A pause therefore never
outlives ``MAX_PAUSE_SECONDS`` unattended: the block that exits after that
point runs one full collection before it returns.
"""

from __future__ import annotations

import gc
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

MAX_PAUSE_SECONDS = 2.0

_lock = threading.Lock()
_depth = 0
_was_enabled = False
_paused_since = 0.0


@contextmanager
def gc_paused() -> Iterator[None]:
    """Disable the cycle collector for the block; concurrent blocks share one pause."""
    global _depth, _was_enabled, _paused_since
    with _lock:
        if _depth == 0:
            _was_enabled = gc.isenabled()
            _paused_since = time.monotonic()
            gc.disable()
        _depth += 1
    try:
        yield
    finally:
        collect_now = False
        with _lock:
            _depth -= 1
            if _depth == 0:
                if _was_enabled:
                    gc.enable()
            elif _was_enabled and time.monotonic() - _paused_since >= MAX_PAUSE_SECONDS:
                _paused_since = time.monotonic()
                collect_now = True
        if collect_now:
            gc.collect()


__all__ = ["MAX_PAUSE_SECONDS", "gc_paused"]
