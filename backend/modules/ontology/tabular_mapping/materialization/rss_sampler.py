"""Bounded process-RSS sampling for long materialization stages."""

from __future__ import annotations

import threading
from collections import deque
from time import perf_counter, sleep

import psutil

_PROCESS = psutil.Process()
_SAMPLE_INTERVAL_SECONDS = 0.25
_SAMPLE_WINDOW_SECONDS = 25 * 60 * 60


def current_rss_mb() -> float:
    return _PROCESS.memory_info().rss / (1024 * 1024)


class ProcessRssSampler:
    """Bounded current-RSS samples used for honest per-stage process peaks."""

    def __init__(self) -> None:
        self._samples: deque[tuple[float, float]] = deque()
        self._lock = threading.Lock()
        self._started = False

    def ensure_started(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        threading.Thread(
            target=self._sample_forever,
            name="materialization-rss-sampler",
            daemon=True,
        ).start()

    def record(self, sampled_at: float, rss_mb: float) -> None:
        cutoff = sampled_at - _SAMPLE_WINDOW_SECONDS
        with self._lock:
            self._samples.append((sampled_at, rss_mb))
            while self._samples and self._samples[0][0] < cutoff:
                self._samples.popleft()

    def peak_since(self, started_at: float, current_rss_mb: float) -> float:
        with self._lock:
            peak_rss_mb = current_rss_mb
            for sampled_at, rss_mb in reversed(self._samples):
                if sampled_at < started_at:
                    break
                peak_rss_mb = max(peak_rss_mb, rss_mb)
            return peak_rss_mb

    def _sample_forever(self) -> None:
        while True:
            sampled_at = perf_counter()
            self.record(sampled_at, current_rss_mb())
            sleep(_SAMPLE_INTERVAL_SECONDS)


PROCESS_RSS_SAMPLER = ProcessRssSampler()

__all__ = ["PROCESS_RSS_SAMPLER", "ProcessRssSampler", "current_rss_mb"]
