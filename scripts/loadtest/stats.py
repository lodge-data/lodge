"""Latency percentiles and error breakdowns over recorded request samples."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    """One finished request. ``status`` is None when no response arrived."""

    endpoint: str
    latency_s: float
    status: int | None
    error: str | None
    detail: str | None
    bytes_in: int

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def failure_key(self) -> str:
        """Group refusals by status and server-stated reason, not by message text alone."""
        status = "transport" if self.status is None else str(self.status)
        if self.error == "http":
            return f"{status} {self.detail or ''}".strip()
        reason = self.error or ""
        if self.detail and self.detail != reason:
            reason = f"{reason}: {self.detail}" if reason else self.detail
        return f"{status} {reason}".strip()


def percentile(sorted_values: list[float], fraction: float) -> float:
    """Linear-interpolated percentile of an ascending list; 0.0 when empty."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = fraction * (len(sorted_values) - 1)
    lower = int(rank)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = rank - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def summarize(samples: list[Sample], wall_s: float) -> dict[str, object]:
    """Latency, throughput and failure breakdown for one group of samples.

    Latency percentiles cover successful requests only: a refusal that returns
    in two milliseconds would otherwise drag p50 down and hide the slow reads.
    Failures are reported separately, with their own latency, so a slow
    timeout is not mistaken for a fast success.
    """
    latencies = sorted(s.latency_s * 1000 for s in samples if s.ok)
    failed = [s for s in samples if not s.ok]
    failures = Counter(s.failure_key for s in failed)
    failed_latencies = sorted(s.latency_s * 1000 for s in failed)
    total = len(samples)
    return {
        "requests": total,
        "ok": len(latencies),
        "failed": len(failed),
        "error_rate": (len(failed) / total) if total else 0.0,
        "throughput_rps": (total / wall_s) if wall_s > 0 else 0.0,
        "ok_throughput_rps": (len(latencies) / wall_s) if wall_s > 0 else 0.0,
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "p99_ms": percentile(latencies, 0.99),
        "max_ms": latencies[-1] if latencies else 0.0,
        "failed_p50_ms": percentile(failed_latencies, 0.50),
        "bytes_in": sum(s.bytes_in for s in samples),
        "failures": dict(failures.most_common()),
    }


def summarize_by_endpoint(samples: list[Sample], wall_s: float) -> dict[str, dict[str, object]]:
    grouped: dict[str, list[Sample]] = {}
    for sample in samples:
        grouped.setdefault(sample.endpoint, []).append(sample)
    return {name: summarize(group, wall_s) for name, group in sorted(grouped.items())}
