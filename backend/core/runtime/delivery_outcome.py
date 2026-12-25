"""Whether the current broker delivery claimed a run, per worker thread.

Recovery re-offers a queued run each time its dispatch reservation expires, so
while one long run holds a single-slot worker Job, every other queued run
collects a duplicate message per expiry. A duplicate's claim is refused (the run finished, or
another delivery owns it), and the Job used to spend a whole container start on each.
``backend.core.ops.worker_job`` reads this record to pass such a delivery and take the next one
in the same container.

Only a delivery whose claims were all refused is a no-op. One that claimed,
never attempted a claim (an actor outside the run lifecycle), or raised keeps
its usual meaning.
"""

from __future__ import annotations

import threading

_state = threading.local()


def reset() -> None:
    _state.claimed = False
    _state.refused = False


def record_claimed() -> None:
    _state.claimed = True


def record_refused() -> None:
    _state.refused = True


def refused_only() -> bool:
    return bool(getattr(_state, "refused", False)) and not getattr(_state, "claimed", False)


__all__ = ["record_claimed", "record_refused", "refused_only", "reset"]
