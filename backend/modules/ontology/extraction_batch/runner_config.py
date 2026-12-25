"""Extraction batch runner: config/state dataclasses + tunables.

Split out of ``runner.py``; see that module for the runner overview.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_DOCUMENT_FAILED,
    SCOPE_KIND_NEVER_RUN,
    SCOPE_KIND_STALE,
)
from backend.modules.asset_graph.runtime.runner import MaterializationRunResult

# A worker's session commits its own partition-key registration + the dispatch
# bookkeeping, so we control the DB write cadence at the runner level.
SessionFactory = Callable[[], Any]
DispatchFn = Callable[..., MaterializationRunResult]

# Counter/heartbeat writes are throttled to at most one per this interval so a
# fast-completing wave of tiny documents does not hammer the batch row. Per-wave
# ownership + pause/cancel checks are a cheap read, not a write, so they still
# run every wave.
_PROGRESS_FLUSH_SECONDS = 2.0
# A "running" batch whose heartbeat is older than this is treated as abandoned
# (its runner crashed), so a resume can claim it over instead of deadlocking.
STALE_HEARTBEAT_SECONDS = 90.0
# Hard ceiling on effective concurrency. The pool is created once at this size
# and the LIVE concurrency (re-read from the batch row every wave, so operators
# can edit it mid-run) is enforced by gating submissions, never by resizing the
# pool. Mirrors ``_MAX_CONCURRENCY`` in
# ``backend/api/admin_ontology/extraction_batches/schemas.py``; defined here
# rather than imported because modules must not import from the api layer
# (the api layer imports from modules, not the reverse).
_MAX_CONCURRENCY_CAP = 12

# Scopes whose already-fresh documents are skipped as a wasted convergent
# no-op. ``all`` and ``selected`` are explicit operator re-runs, so their fresh
# documents ARE re-extracted; ``stale`` / ``never_run`` skip a document that
# became fresh (e.g. the sensor extracted it) between scope resolution and
# dispatch on a resume.
_SKIP_FRESH_SCOPES: frozenset[str] = frozenset({SCOPE_KIND_STALE, SCOPE_KIND_NEVER_RUN})

# Substrings that mark a provider rate-limit (HTTP 429). Extraction errors
# bubble up as the ``entities`` asset run-result error string (or a raised
# exception), so we match on the surfaced text rather than an exception type
# the LLM providers do not share.
_RATE_LIMIT_MARKERS: tuple[str, ...] = (
    "429",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "toomanyrequests",
)


def _looks_like_rate_limit(message: str | None) -> bool:
    if not message:
        return False
    lowered = message.lower()
    return any(marker in lowered for marker in _RATE_LIMIT_MARKERS)


@dataclass(frozen=True)
class _BatchRunConfig:
    concurrency: int
    chunk_size_tokens: int
    rate_limit_stop: int
    project_relationships: bool

    @classmethod
    def from_snapshot(cls, snapshot: dict[str, Any]) -> "_BatchRunConfig":
        from backend.config import settings

        snapshot = snapshot or {}
        concurrency = int(snapshot.get("concurrency") or settings.extraction_default_concurrency)
        chunk = int(snapshot.get("chunk_size_tokens") or settings.extraction_chunk_size_tokens)
        rate_stop_raw = snapshot.get("rate_limit_stop")
        rate_stop = (
            int(rate_stop_raw)
            if rate_stop_raw is not None
            else int(settings.extraction_rate_limit_stop)
        )
        return cls(
            concurrency=max(1, min(_MAX_CONCURRENCY_CAP, concurrency)),
            chunk_size_tokens=max(1, chunk),
            rate_limit_stop=max(0, rate_stop),
            project_relationships=bool(snapshot.get("project_relationships", True)),
        )


@dataclass(frozen=True)
class _Claim:
    """The batch state a fenced runner needs after winning the ownership claim."""

    config: _BatchRunConfig
    scope_kind: str
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    selected_ids: list[uuid.UUID]
    first_run: bool
    base_rate_limit_hits: int


@dataclass(frozen=True)
class _DocOutcome:
    """One document's terminal outcome in the pool."""

    document_id: uuid.UUID
    status: str  # BATCH_DOCUMENT_{SUCCEEDED,FAILED,SKIPPED}
    rate_limited: bool = False
    error: str | None = None


# Consecutive document failures of ANY kind pause the batch. This is the
# generic sibling of the rate-limit breaker: a systemic fault (disk full,
# provider outage, credential expiry) fails every document instantly, and
# without this stop a batch burns through its entire scope recording noise.
# Fixed rather than configurable: 15 consecutive failures is never a healthy
# corpus, and pausing is one click to undo.
_CONSECUTIVE_FAILURE_STOP = 15


@dataclass
class _RateState:
    """Rate-limit accounting for the circuit breaker.

    Counters that map onto documents (succeeded/failed/skipped) are derived
    from the child table on flush; rate-limit hits are a cumulative event count
    that is not a per-document fact, so it is tracked here as base + this run's
    delta.
    """

    base_rate_limit_hits: int
    delta_rate_limit_hits: int = 0
    consecutive_rate_limits: int = 0
    consecutive_failures: int = 0
    last_failure_error: str | None = None

    def record(self, outcome: _DocOutcome) -> None:
        if outcome.rate_limited:
            self.delta_rate_limit_hits += 1
            self.consecutive_rate_limits += 1
        else:
            self.consecutive_rate_limits = 0
        if outcome.status == BATCH_DOCUMENT_FAILED:
            self.consecutive_failures += 1
            if outcome.error:
                self.last_failure_error = outcome.error
        else:
            self.consecutive_failures = 0

    @property
    def total_rate_limit_hits(self) -> int:
        return self.base_rate_limit_hits + self.delta_rate_limit_hits


def _default_session_factory() -> SessionFactory:
    from backend.workers.runtime import get_session

    return get_session


def _heartbeat_fresh(heartbeat_at: datetime | None, now: datetime) -> bool:
    if heartbeat_at is None:
        return False
    if heartbeat_at.tzinfo is None:
        heartbeat_at = heartbeat_at.replace(tzinfo=timezone.utc)
    return (now - heartbeat_at) < timedelta(seconds=STALE_HEARTBEAT_SECONDS)


__all__ = [
    "SessionFactory",
    "DispatchFn",
    "_MAX_CONCURRENCY_CAP",
    "_PROGRESS_FLUSH_SECONDS",
    "_SKIP_FRESH_SCOPES",
    "_CONSECUTIVE_FAILURE_STOP",
    "_looks_like_rate_limit",
    "_BatchRunConfig",
    "_Claim",
    "_DocOutcome",
    "_RateState",
    "_default_session_factory",
    "_heartbeat_fresh",
    "STALE_HEARTBEAT_SECONDS",
]
