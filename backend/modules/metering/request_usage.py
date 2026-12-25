"""Request usage recorded in aggregate, and allowances checked without a lock.

A request used to reserve and settle two ``usage_admissions`` rows and move two
hot balance rows under a tenant-wide lock. Request usage is a pure count (and,
at completion, the bytes sent), so it is recorded the way it is consumed:

* each process counts admitted requests and sent bytes per scope, metric and
  minute in memory;
* every ``FLUSH_INTERVAL_S`` (or once ``FLUSH_THRESHOLD`` units are waiting) the
  buckets that changed are written in one transaction as ONE ``usage_admissions``
  row per process, scope, metric and minute plus one balance update per bucket;
* the row stores the bucket's cumulative total, so a flush that is retried after
  an ambiguous failure writes the same number again and the balance moves by
  the difference only. Totals stay exact, and invoices, ``committed_usage`` and
  the expiry sweep read the same table in the same way.

A process that is killed loses at most the buckets it had not yet flushed (one
interval). A graceful shutdown flushes first.

Allowances for these metrics are checked against a snapshot of the committed
balance (refreshed every ``SNAPSHOT_REFRESH_S`` by the maintenance loop) plus
this process's unflushed usage. Usage only grows within a period, so a snapshot
at or over the limit proves exhaustion and refuses without a query. While the
estimate is more than ``REQUEST_MARGIN`` requests (``EGRESS_MARGIN`` bytes) under
the limit the check is a few dictionary lookups; inside that margin the caller
takes the exact path (the tenant-wide lock, as before), so the limit itself is
enforced exactly. A request admitted from a stale snapshot can only exceed the
limit if the whole deployment admits more than ``REQUEST_MARGIN`` requests
within one refresh interval plus one flush interval (about 2 s), more than 2,000
requests per second.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import datetime, timezone

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.metering.admission import AdmissionRefused, committed_usage
from backend.modules.metering.balances import record_usage
from backend.modules.metering.minute_totals import MinuteTotals
from backend.modules.metering.minute_totals import minute as minute_of
from backend.modules.metering.periods import period_cutoff as _period_cutoff
from backend.modules.metering.policy import ResourcePolicy

logger = logging.getLogger(__name__)

FLUSH_INTERVAL_S = 1.0
FLUSH_THRESHOLD = 256
SNAPSHOT_REFRESH_S = 1.0
SNAPSHOT_HARD_STALE_S = 5.0
SNAPSHOT_IDLE_S = 60.0
REQUEST_MARGIN = 4096
EGRESS_MARGIN = 256 * 1024 * 1024
REQUEST_METRICS = ("api_calls", "egress_bytes")
_MARGINS = {"api_calls": REQUEST_MARGIN, "egress_bytes": EGRESS_MARGIN}

SessionFactory = Callable[[], AbstractContextManager[Session]]
_Bucket = tuple[uuid.UUID | None, str, datetime]

# One row per (process, scope, minute, metric); cumulative total, idempotent to retry.
_UPSERT = text(
    """
    WITH prior AS (
        SELECT actual FROM usage_admissions WHERE operation_id = :operation_id AND metric = :metric
    )
    INSERT INTO usage_admissions
        (id, tenant_id, operation_id, metric, reserved, actual, status, payer,
         started_at, settled_at, details)
    VALUES
        (:id, :tenant_id, :operation_id, :metric, :total, :total, 'completed', 'lodge',
         :started_at, now(), CAST(:details AS jsonb))
    ON CONFLICT (operation_id, metric) DO UPDATE
        SET reserved = EXCLUDED.actual, actual = EXCLUDED.actual, settled_at = now()
    RETURNING actual - COALESCE((SELECT actual FROM prior), 0) AS delta
    """
)
_DETAILS = '{"kind": "request", "aggregate": "minute", "project_id": null}'


class UsageBuffer:
    """Request usage per scope, metric and minute (``minute_totals``), plus what is unflushed."""

    def __init__(self) -> None:
        self.process_id = uuid.uuid4()
        self._totals: MinuteTotals[_Bucket] = MinuteTotals(width=1)
        self._unflushed: dict[tuple[uuid.UUID | None, str], int] = {}

    def add(
        self, tenant_id: uuid.UUID | None, metric: str, quantity: int, now: datetime | None = None
    ) -> None:
        if quantity <= 0:
            return
        self._totals.add((tenant_id, metric, minute_of(now)), (quantity,))
        scope = (tenant_id, metric)
        self._unflushed[scope] = self._unflushed.get(scope, 0) + quantity

    def unflushed(self, tenant_id: uuid.UUID | None, metric: str) -> int:
        return self._unflushed.get((tenant_id, metric), 0)

    def waiting(self) -> int:
        """Requests counted but not yet written (bytes never trigger an early flush)."""
        return sum(n for (_scope, metric), n in self._unflushed.items() if metric == "api_calls")

    def take_dirty(self) -> list[tuple[_Bucket, int, int]]:
        """Changed buckets as ``(bucket, cumulative_total, newly_taken)``."""
        # Ordered: each bucket moves a shared balance row, and a stable order keeps
        # two processes' flushes from deadlocking on them.
        taken = [
            (key, total, newly)
            for key, (total,), (newly,) in self._totals.take_dirty(
                order=lambda k: (str(k[0] or ""), k[1], k[2])
            )
        ]
        for (tenant_id, metric, _minute), _total, newly in taken:
            scope = (tenant_id, metric)
            self._unflushed[scope] = max(0, self._unflushed.get(scope, 0) - newly)
        return taken

    def restore(self, taken: list[tuple[_Bucket, int, int]]) -> None:
        """A flush failed: mark the buckets changed again."""
        self._totals.restore([(key, (total,), (newly,)) for key, total, newly in taken])
        for (tenant_id, metric, _minute), _total, newly in taken:
            scope = (tenant_id, metric)
            self._unflushed[scope] = self._unflushed.get(scope, 0) + newly

    def evict_closed(self, now: datetime | None = None) -> None:
        """Forget minutes that can no longer change and are already written."""
        self._totals.evict_closed(now)


def write_buckets(
    session: Session, process_id: uuid.UUID, taken: list[tuple[_Bucket, int, int]]
) -> None:
    """Upsert each bucket's cumulative total and move the balance by what is new."""
    for (tenant_id, metric, minute), total, _newly in taken:
        operation_id = uuid.uuid5(process_id, f"{tenant_id or 'deployment'}:{minute.isoformat()}")
        delta = session.execute(
            _UPSERT,
            {
                "id": uuid.uuid4(),
                "tenant_id": tenant_id,
                "operation_id": operation_id,
                "metric": metric,
                "total": total,
                "started_at": minute,
                "details": _DETAILS,
            },
        ).scalar_one()
        if delta:
            record_usage(session, tenant_id, metric, "lodge", int(delta), minute)


class Snapshot:
    __slots__ = ("since", "value", "taken", "touched")

    def __init__(self, since: datetime, value: int, taken: float, touched: float) -> None:
        self.since = since
        self.value = value
        self.taken = taken
        self.touched = touched


class AllowanceGuard:
    """Lock-free allowance checks for request quantities."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._snapshots: dict[tuple[uuid.UUID | None, str, str], Snapshot] = {}

    @staticmethod
    def _relevant(tenant_id: uuid.UUID | None, policy: ResourcePolicy):
        # A priced tenant allowance admits past its limit; nothing invoices the
        # deployment, so its ceiling stays hard.
        return [
            a
            for a in policy.allowances
            if a.metric in REQUEST_METRICS and not (a.billed and tenant_id is not None)
        ]

    def _load(self, factory: SessionFactory, tenant_id, metric: str, since: datetime) -> int:
        with factory() as session:
            used, pending = committed_usage(
                session, tenant_id=tenant_id, metric=metric, since=since
            )
        return used + pending

    async def check(
        self,
        tenant_id: uuid.UUID | None,
        policy: ResourcePolicy,
        buffer: UsageBuffer,
        factory: SessionFactory,
    ) -> bool:
        """Raise ``AdmissionRefused`` if an allowance is provably exhausted.

        Returns True when an allowance is within its margin and the exact,
        locked check must decide.
        """
        exact = False
        now = datetime.now(timezone.utc)
        for allowance in self._relevant(tenant_id, policy):
            metric = allowance.metric
            since = _period_cutoff(allowance.period, now)
            key = (tenant_id, metric, allowance.period)
            clock = self._clock()
            snap = self._snapshots.get(key)
            if snap is None or snap.since != since or clock - snap.taken > SNAPSHOT_HARD_STALE_S:
                value = await asyncio.to_thread(self._load, factory, tenant_id, metric, since)
                snap = self._snapshots[key] = Snapshot(since, value, self._clock(), clock)
            snap.touched = clock
            estimate = snap.value + buffer.unflushed(tenant_id, metric)
            needed = 1 if metric == "api_calls" else 0
            if estimate >= allowance.limit or estimate + needed > allowance.limit:
                raise AdmissionRefused(metric, policy.exhausted_reason)
            if allowance.limit - estimate <= _MARGINS[metric]:
                exact = True
        return exact

    def refresh_due(self) -> list[tuple[tuple[uuid.UUID | None, str, str], Snapshot]]:
        clock = self._clock()
        due = []
        for key, snap in list(self._snapshots.items()):
            if clock - snap.touched > SNAPSHOT_IDLE_S:
                del self._snapshots[key]
            elif clock - snap.taken >= SNAPSHOT_REFRESH_S:
                due.append((key, snap))
        return due

    def reload(self, factory: SessionFactory, due) -> None:
        """Reload ``due`` snapshots (runs in a worker thread, one session)."""
        with factory() as session:
            for (tenant_id, metric, _period), snap in due:
                used, pending = committed_usage(
                    session, tenant_id=tenant_id, metric=metric, since=snap.since
                )
                snap.value = used + pending
                snap.taken = self._clock()
