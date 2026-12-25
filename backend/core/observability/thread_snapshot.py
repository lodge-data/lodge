"""One-instant stack snapshot of every live thread, without frame locals.

Shared by the admin thread-dump endpoint and the API stall watchdog. Each
frame reports only ``[filename, lineno, function]``: locals can hold database
rows, credentials, and request payloads, so they are never captured.
"""

from __future__ import annotations

import sys
import threading
from types import FrameType
from typing import Optional

from pydantic import BaseModel

# Per-thread frame cap. The number is chosen to cover realistic
# call depths (FastAPI request handler → services → sqlalchemy
# → driver is typically 20-40 frames) while rejecting the
# pathological "recursive forever" stacks where a dump would
# otherwise bloat to MBs.
MAX_FRAMES_PER_THREAD = 50


class Frame(BaseModel):
    filename: str
    lineno: int
    function: str


class ThreadSnapshot(BaseModel):
    """One thread's current stack.

    ``name`` is the thread's ``name`` attribute (falls back to
    ``f"Thread-{ident}"`` for threads never given a name by
    their creator — typically worker pool threads).

    ``frames`` lists innermost-first so the top of the list is
    the deepest currently-executing call. This matches Python's
    own ``traceback.print_stack()`` output and is what an
    operator skimming the dump will read first.

    ``truncated=True`` flags when the 50-frame cap was hit so a
    reader knows the bottom of the stack is missing, not
    absent.
    """

    id: int
    name: str
    daemon: bool
    frames: list[Frame]
    truncated: bool


def _thread_metadata_by_ident() -> dict[int, tuple[str, bool]]:
    """Build a map from thread-id → (name, daemon) by asking
    the ``threading`` module for every live thread. Threads
    that ``sys._current_frames()`` reports but ``threading``
    doesn't track (rare — e.g. native threads spawned by a C
    extension) get a synthetic ``Thread-{id}`` name.
    """
    return {
        t.ident: (t.name or f"Thread-{t.ident}", t.daemon)
        for t in threading.enumerate()
        if t.ident is not None
    }


def snapshot_threads(max_frames: int = MAX_FRAMES_PER_THREAD) -> list[ThreadSnapshot]:
    """Return a one-instant snapshot of every live thread.

    Pure function, no I/O, safe to call from a request handler.
    ``sys._current_frames()`` is the same primitive
    ``faulthandler.dump_traceback`` uses internally; the
    underscore is a CPython implementation-detail signal, not
    a stability risk.
    """
    frames_by_ident = sys._current_frames()
    metadata = _thread_metadata_by_ident()
    snapshots: list[ThreadSnapshot] = []
    for ident, frame in frames_by_ident.items():
        name, daemon = metadata.get(ident, (f"Thread-{ident}", False))
        # Walk the frame chain. ``frame.f_back`` points at the
        # CALLER, so iterating down from the top gives
        # innermost-first — what traceback.print_stack prints.
        walked: list[Frame] = []
        truncated = False
        current: Optional[FrameType] = frame
        while current is not None:
            if len(walked) >= max_frames:
                truncated = True
                break
            walked.append(
                Frame(
                    filename=current.f_code.co_filename,
                    lineno=current.f_lineno,
                    function=current.f_code.co_name,
                )
            )
            current = current.f_back
        snapshots.append(
            ThreadSnapshot(
                id=ident,
                name=name,
                daemon=daemon,
                frames=walked,
                truncated=truncated,
            )
        )
    # Stable ordering by thread id so repeated polls render a
    # consistent table in the admin UI (threads aren't
    # semantically ordered, but stable-by-id beats dict-order
    # for readability).
    snapshots.sort(key=lambda s: s.id)
    return snapshots
