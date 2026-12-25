"""Bound shell execution time without charging time spent awaiting a person."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager


class ApprovalAwareDeadline:
    def __init__(
        self,
        timeout_seconds: int,
        max_approval_wait_seconds: int,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clock = clock
        now = clock()
        self._deadline = now + timeout_seconds
        self._hard_deadline = self._deadline + max_approval_wait_seconds
        self._max_approval_wait = max_approval_wait_seconds
        self._approval_wait = 0.0
        self._waiting_since: float | None = None
        self._lock = threading.Lock()

    @contextmanager
    def waiting_for_approval(self) -> Iterator[None]:
        with self._lock:
            now = self._clock()
            if now < self._deadline and now < self._hard_deadline:
                self._waiting_since = now
        try:
            yield
        finally:
            with self._lock:
                if self._waiting_since is not None:
                    elapsed = self._clock() - self._waiting_since
                    self._approval_wait += elapsed
                    self._deadline += elapsed
                    self._waiting_since = None

    def expired(self) -> bool:
        with self._lock:
            now = self._clock()
            current_wait = 0.0 if self._waiting_since is None else now - self._waiting_since
            return (
                now >= self._hard_deadline
                or (self._approval_wait + current_wait >= self._max_approval_wait)
                or (self._waiting_since is None and now >= self._deadline)
            )


class DeadlineCancellation(threading.Event):
    """Expose cancellation or deadline expiry as one subprocess stop signal."""

    def __init__(self, deadline: ApprovalAwareDeadline, cancelled: threading.Event | None) -> None:
        super().__init__()
        self._deadline = deadline
        self._cancelled = cancelled

    def is_set(self) -> bool:
        return (
            super().is_set()
            or (self._cancelled is not None and self._cancelled.is_set())
            or self._deadline.expired()
        )

    def wait(self, timeout: float | None = None) -> bool:
        end = None if timeout is None else time.monotonic() + timeout
        while not self.is_set():
            remaining = None if end is None else end - time.monotonic()
            if remaining is not None and remaining <= 0:
                return False
            super().wait(0.05 if remaining is None else min(0.05, remaining))
        return True
