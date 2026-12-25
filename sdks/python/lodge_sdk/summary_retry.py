"""Transparent retry of a summary read the server answered with a retryable refusal.

A cohort summary projection's first build can outlast the server's own bounded
wait; the server then answers 503 with ``detail.code`` ``summary_projection_warming``
and a retry hint. The same shape covers a busy summary lane (503 with
``Retry-After``) and a rate limit (429). Callers never see the warm-up.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional, TypeVar

from lodge_sdk.errors import ApiError

T = TypeVar("T")

RETRYABLE_STATUSES = frozenset({429, 502, 503, 504})


@dataclass(frozen=True)
class SummaryRetryPolicy:
    #: Total time spent retrying one read before its error is raised.
    budget_seconds: float = 120.0
    #: First backoff when the server sent no hint; doubles up to ``max_delay_seconds``.
    initial_delay_seconds: float = 1.0
    max_delay_seconds: float = 10.0
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)
    now: Callable[[], float] = field(default=time.monotonic, repr=False)


def retry_summary_read(read: Callable[[], T], policy: Optional[SummaryRetryPolicy] = None) -> T:
    policy = policy or SummaryRetryPolicy()
    started = policy.now()
    backoff = policy.initial_delay_seconds
    while True:
        try:
            return read()
        except ApiError as error:
            if (
                error.code == "summary_projection_unavailable"
                or error.status not in RETRYABLE_STATUSES
            ):
                raise
            hint = error.retry_after if error.retry_after is not None else backoff
            delay = min(max(hint, 0.0), policy.max_delay_seconds)
            if policy.now() - started + delay > policy.budget_seconds:
                raise
            policy.sleep(delay)
            backoff = min(backoff * 2, policy.max_delay_seconds)


__all__ = ["RETRYABLE_STATUSES", "SummaryRetryPolicy", "retry_summary_read"]
