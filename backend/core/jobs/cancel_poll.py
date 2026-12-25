"""Answer "should this run stop?" from at most one lookup per interval.

Long loops ask before every row, request or record. The full answer can cost a
database read or a credential check, so callers within the interval share the
last one. A connector sync asks from its event loop and its request threads at
once, so one caller refreshes while the rest keep the last answer instead of
waiting. A cancellation, once seen, sticks. A lookup that raises is not cached:
the next caller looks again and sees the same error.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable

#: How stale a run's view of its cancel state may be by default.
CANCEL_POLL_SECONDS = 2.0


class CancelPoll:
    def __init__(
        self,
        read: Callable[[], bool],
        *,
        interval: float = CANCEL_POLL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read = read
        self._interval = interval
        self._clock = clock
        self._refreshing = threading.Lock()
        self._checked_at = -math.inf
        self._cancelled = False

    def __call__(self) -> bool:
        if self._cancelled:
            return True
        if self._clock() - self._checked_at < self._interval:
            return False
        if not self._refreshing.acquire(blocking=False):
            return False
        try:
            self._cancelled = bool(self._read())
            self._checked_at = self._clock()
        finally:
            self._refreshing.release()
        return self._cancelled
