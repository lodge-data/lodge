"""Process-memory sampling shared by relationship performance evidence."""

from __future__ import annotations

import os
import threading

import psutil


class PeakRssSampler:
    """Sample absolute process RSS without instrumenting Python allocations."""

    def __init__(self, interval_seconds: float = 0.01) -> None:
        self._interval_seconds = interval_seconds
        self._process = psutil.Process(os.getpid())
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self.peak_bytes = self._process.memory_info().rss

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        self._thread.join()
        self.peak_bytes = max(self.peak_bytes, self._process.memory_info().rss)

    def _sample(self) -> None:
        while not self._stopped.wait(self._interval_seconds):
            self.peak_bytes = max(self.peak_bytes, self._process.memory_info().rss)


__all__ = ["PeakRssSampler"]
