"""Serialize physical storage admission across uploads and warehouse writers.

Admission reads a per-scope ``storage_bytes`` gauge (the latest
``usage_events`` row for the scope) and applies each write's delta under the
scope's advisory lock, so a write costs one indexed row read and one insert
instead of a listing of every object the tenant owns.

The gauge is authoritative because every change to it happens under that
lock:

* writes and deletes through the storage wrappers apply their exact delta;
* the periodic sampler (``backend.modules.metering.storage_sampler``) lists
  outside the lock, then records the listing plus every write delta that
  landed while it was listing (:func:`record_storage_sample`);
* a scope with no gauge, or one whose last listing is older than three sampler
  intervals, is listed once under the lock before admission
  (:func:`_reconciled_gauges`).

Drift only ever comes from writes that bypass the wrappers or from failed
gauge bookkeeping after a completed write; the next complete listing removes
it. An incomplete listing never becomes a gauge, and admission refuses when
the scope cannot be measured completely.
"""

import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, func, select, text
from sqlmodel import Session, col

from backend.config import settings
from backend.core.db.session import get_control_session
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.usage.events import UsageEvent
from backend.modules.metering.resources import resource_policy
from backend.modules.metering.write_gate import free_limit_message
from backend.modules.object_storage.allowance_exemption import tenant_allowance_is_exempt
from backend.modules.object_storage.base import StorageUsage
from backend.modules.tenants.settings import get_effective_tenant_quota

logger = logging.getLogger(__name__)

STORAGE_METRIC = "storage_bytes"
_DEFAULT_SAMPLER_CRON = "0 */6 * * *"
#: A gauge whose last complete listing is older than this many sampler
#: intervals is listed again before admission. One missed sample is normal
#: (deploys, slow ticks); three means the sampler is not reaching the scope.
_STALE_AFTER_SAMPLER_INTERVALS = 3
#: Marks a gauge that must be listed before the next admission.
_UNRECONCILED = datetime(1970, 1, 1, tzinfo=UTC)
_WRITE = "storage_write"
_UNMEASURED_WRITE = "storage_write_unmeasured"
_LOCK_SQL = text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))")

Scope = UUID | None


@dataclass(frozen=True)
class StorageGauge:
    total_bytes: int
    object_count: int
    #: When the complete listing this gauge descends from started.
    reconciled_at: datetime


def _lock_scopes(session: Session, scopes: Iterable[Scope]) -> None:
    # Always the same order (deployment, then tenant) as every other storage
    # writer, so a tenant cap and a deployment cap never lock inversely.
    for scope in scopes:
        session.execute(_LOCK_SQL, {"scope": f"tenant-storage:{scope}"})


def _database_now(session: Session) -> datetime:
    # One clock for every gauge row, read under the lock: the latest row by
    # emitted_at is then the last one written, whichever replica wrote it.
    return session.execute(text("SELECT clock_timestamp()")).scalar_one()


def gauge_max_age() -> timedelta:
    """Three sampler intervals (the widest gap of the configured cron)."""
    from croniter import croniter

    from backend.core.ops.scheduled_tasks.base import resolve_cron

    cron = resolve_cron(_DEFAULT_SAMPLER_CRON, settings.scheduled_storage_metering_cron)
    runs = croniter(cron, datetime.now(UTC))
    fires = [runs.get_next(datetime) for _ in range(8)]
    interval = max(later - earlier for earlier, later in zip(fires, fires[1:]))
    return interval * _STALE_AFTER_SAMPLER_INTERVALS


def _scope_filter(scope: Scope) -> Any:
    column = col(UsageEvent.tenant_id)
    return column.is_(None) if scope is None else column == scope


def latest_storage_gauge(session: Session, scope: Scope) -> StorageGauge | None:
    """The scope's current gauge, or None when it has never been measured."""
    # Deployment rows carry no tenant; read them without one so tenant row
    # security does not hide them from a request running for a tenant.
    with tenant_scope(scope):
        row = session.execute(
            select(col(UsageEvent.quantity), col(UsageEvent.details), col(UsageEvent.emitted_at))
            .where(col(UsageEvent.metric) == STORAGE_METRIC, _scope_filter(scope))
            .order_by(col(UsageEvent.emitted_at).desc())
            .limit(1)
        ).first()
    if row is None:
        return None
    details = row.details or {}
    reconciled = details.get("reconciled_at")
    return StorageGauge(
        total_bytes=int(row.quantity),
        object_count=int(details.get("object_count") or 0),
        # Rows written before the gauge existed came from a complete listing
        # taken when they were emitted.
        reconciled_at=datetime.fromisoformat(reconciled)
        if isinstance(reconciled, str)
        else row.emitted_at,
    )


def _record_gauge(
    session: Session,
    scope: Scope,
    gauge: StorageGauge,
    *,
    source: str,
    delta_bytes: int | None = None,
    delta_objects: int | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    from backend.modules.metering import record_usage

    details: dict[str, Any] = {
        **(extra or {}),
        "source": source,
        "object_count": gauge.object_count,
        "reconciled_at": gauge.reconciled_at.isoformat(),
    }
    if delta_bytes is not None:
        details["delta_bytes"] = delta_bytes
        details["delta_objects"] = delta_objects
    with tenant_scope(scope):
        record_usage(
            session,
            tenant_id=scope,
            metric=STORAGE_METRIC,
            quantity=gauge.total_bytes,
            details=details,
            emitted_at=_database_now(session),
        )


def _complete_listing(usage: Callable[[Scope], StorageUsage], scope: Scope) -> StorageUsage:
    from backend.modules.object_storage.quota import StorageQuotaExceededError

    current = usage(scope)
    if current.truncated or current.total_bytes < 0:
        raise StorageQuotaExceededError("Storage usage is incomplete")
    return current


def _reconciled_gauges(
    session: Session,
    scopes: list[Scope],
    usage: Callable[[Scope], StorageUsage],
) -> dict[Scope, StorageGauge]:
    """Lock the scopes and return a current gauge for each.

    A scope with no gauge, or with a stale one, is listed once under the lock
    and the result committed before admission continues, so a refused or
    failed write never discards the listing and the next writer reads it
    instead of listing again. The commit releases the locks; they are taken
    again and every gauge re-read, since another writer may have moved one.
    """
    from backend.modules.object_storage.quota import StorageQuotaExceededError

    _lock_scopes(session, scopes)
    gauges = {scope: latest_storage_gauge(session, scope) for scope in scopes}
    oldest_fresh = _database_now(session) - gauge_max_age()
    unmeasured = [
        scope
        for scope, gauge in gauges.items()
        if gauge is None or gauge.reconciled_at < oldest_fresh
    ]
    if unmeasured:
        for scope in unmeasured:
            listed_at = _database_now(session)
            current = _complete_listing(usage, scope)
            _record_gauge(
                session,
                scope,
                StorageGauge(current.total_bytes, current.object_count, listed_at),
                source="storage_reconcile",
            )
        session.commit()
        _lock_scopes(session, scopes)
        gauges = {scope: latest_storage_gauge(session, scope) for scope in scopes}
    measured: dict[Scope, StorageGauge] = {}
    for scope, gauge in gauges.items():
        if gauge is None:
            raise StorageQuotaExceededError("Storage usage is unavailable")
        measured[scope] = gauge
    return measured


def _storage_limits(
    session: Session, tenant_id: Scope, deployment_max_bytes: int | None
) -> dict[Scope, int]:
    limits: dict[Scope, int] = {}
    scopes: list[Scope] = [None, tenant_id] if tenant_id is not None else [None]
    for scope in scopes:
        policy = resource_policy(session, scope)
        values = (
            [
                a.limit
                for a in policy.allowances
                if a.metric == STORAGE_METRIC and not (a.billed and scope is not None)
            ]
            if policy
            else []
        )
        legacy = deployment_max_bytes
        if scope is not None:
            gigabytes = get_effective_tenant_quota(
                session, scope, "max_storage_gb", default_on_error=0
            )
            legacy = gigabytes * 1024**3 if gigabytes is not None else None
        if legacy is not None:
            values.append(legacy)
        if values:
            limits[scope] = min(values)
    return limits


def _exhausted(session: Session, scope: Scope) -> Exception:
    """The refusal for a full store.

    A Free or Growth trial organization is told it can upgrade, anyone else
    that storage is full.
    """
    from backend.modules.object_storage.quota import (
        FreeStorageLimitReached,
        StorageQuotaExceededError,
    )

    policy = resource_policy(session, scope) if scope is not None else None
    if policy is not None and policy.free:
        trial = policy.growth_trial
        return FreeStorageLimitReached(free_limit_message("storage", trial=trial), trial=trial)
    return StorageQuotaExceededError("Storage capacity exceeded")


def _capacity_unconfigured(tenant_id: Scope, deployment_max_bytes: int | None) -> bool:
    return (
        tenant_id is None
        and deployment_max_bytes is None
        and settings.deployment_resource_limits is None
        and not settings.metering_enabled
    )


@contextmanager
def storage_capacity(
    *,
    tenant_id: UUID | None,
    usage: Callable[[UUID | None], StorageUsage],
    tenant_usage_complete: bool,
    incoming_bytes: int | None = None,
    existing_bytes: Callable[[], int | None] = lambda: None,
    written_bytes: Callable[[], int] | None = None,
    deployment_max_bytes: int | None = None,
) -> Iterator[None]:
    """Check before writing, never interrupt a stream already admitted.

    A known-size upload must fit in full. Native warehouse streams have no
    final size until Parquet/Avro closes: admit while capacity remains and
    record the complete resulting footprint, measured by ``written_bytes``
    after the stream closes. ``existing_bytes`` returns the size of the object
    being replaced, or None when the key is new. Locks cover the entire write
    so concurrent writers observe the completed file before their next
    decision. ``usage`` lists a scope; admission calls it only to seed or
    reconcile a gauge.
    """
    from backend.modules.object_storage.quota import StorageQuotaExceededError

    if _capacity_unconfigured(tenant_id, deployment_max_bytes):
        yield
        return

    with get_control_session() as session:
        limits = _storage_limits(session, tenant_id, deployment_max_bytes)
        if tenant_id is not None and tenant_id in limits and not tenant_usage_complete:
            raise StorageQuotaExceededError(
                "Tenant storage limits require tenant-scoped object storage"
            )
        if not limits:
            yield
            return
        gauges = _reconciled_gauges(session, list(limits), usage)
        existing = existing_bytes()
        replaced = existing or 0
        exempt = tenant_allowance_is_exempt()
        for scope, limit in limits.items():
            if exempt and scope is not None:
                continue
            total = gauges[scope].total_bytes
            if incoming_bytes is None:
                exhausted = total >= limit
            else:
                exhausted = total - replaced + incoming_bytes > limit
            if exhausted:
                raise _exhausted(session, scope)
        yield
        try:
            _record_write(session, gauges, incoming_bytes, written_bytes, existing)
            session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "Storage write completed but gauge recording failed; inventory will reconcile"
            )


def _record_write(
    session: Session,
    gauges: dict[Scope, StorageGauge],
    incoming_bytes: int | None,
    written_bytes: Callable[[], int] | None,
    existing: int | None,
) -> None:
    size = incoming_bytes
    if size is None and written_bytes is not None:
        try:
            size = written_bytes()
        except Exception:
            logger.exception("Stored size of a completed warehouse write is unavailable")
    if size is None:
        # Unknown footprint: keep the gauge but require a listing before the
        # next admission, so the write is never left uncounted.
        for scope, gauge in gauges.items():
            _record_gauge(
                session,
                scope,
                StorageGauge(gauge.total_bytes, gauge.object_count, _UNRECONCILED),
                source=_UNMEASURED_WRITE,
            )
        return
    delta_bytes = size - (existing or 0)
    delta_objects = 0 if existing is not None else 1
    for scope, gauge in gauges.items():
        _record_gauge(
            session,
            scope,
            StorageGauge(
                total_bytes=max(0, gauge.total_bytes + delta_bytes),
                object_count=max(0, gauge.object_count + delta_objects),
                reconciled_at=gauge.reconciled_at,
            ),
            source=_WRITE,
            delta_bytes=delta_bytes,
            delta_objects=delta_objects,
        )


@contextmanager
def storage_release(
    *,
    tenant_id: UUID | None,
    tenant_usage_complete: bool,
    stored_bytes: Callable[[], int | None],
    deployment_max_bytes: int | None = None,
) -> Iterator[None]:
    """Decrement the gauges by the size of an object the block deletes.

    ``stored_bytes`` returns the object's size, or None when it does not
    exist. The size is read and the gauge moved under the same locks as
    admission, so two deletes of one object free its bytes once. Gauge
    bookkeeping never blocks a delete: when it cannot run, the gauge keeps the
    deleted bytes (refusing early, never late) until the sampler's next
    complete listing.
    """
    if _capacity_unconfigured(tenant_id, deployment_max_bytes):
        yield
        return

    with get_control_session() as session:
        tracked: dict[Scope, StorageGauge] = {}
        size: int | None = None
        try:
            limits = _storage_limits(session, tenant_id, deployment_max_bytes)
            if tenant_id is not None and tenant_id in limits and not tenant_usage_complete:
                # Admission refuses these writes; there is no tenant gauge.
                del limits[tenant_id]
            if limits:
                _lock_scopes(session, limits)
                size = stored_bytes()
                for scope in limits:
                    gauge = latest_storage_gauge(session, scope)
                    if gauge is not None:
                        tracked[scope] = gauge
        except Exception:
            session.rollback()
            tracked = {}
            logger.exception("Storage gauge unavailable for a delete; inventory will reconcile")
        yield
        if size is None or not tracked:
            return
        try:
            for scope, gauge in tracked.items():
                _record_gauge(
                    session,
                    scope,
                    StorageGauge(
                        total_bytes=max(0, gauge.total_bytes - size),
                        object_count=max(0, gauge.object_count - 1),
                        reconciled_at=gauge.reconciled_at,
                    ),
                    source="storage_delete",
                    delta_bytes=-size,
                    delta_objects=-1,
                )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "Storage delete completed but gauge recording failed; inventory will reconcile"
            )


def record_storage_sample(
    session: Session,
    *,
    scope: Scope,
    usage: StorageUsage,
    listed_at: datetime,
    source: str,
    extra: dict[str, Any] | None = None,
) -> int:
    """Record a complete listing that started at ``listed_at`` as the gauge.

    The listing ran without the lock, so writes admitted meanwhile may be
    missing from it. Their recorded growth is added back under the lock; a
    write the listing did see is then counted twice until the next sample,
    which only refuses early. Shrinking deltas are not added back for the same
    reason, and a write of unknown size in that window leaves the gauge
    marked for a listing before the next admission. Does not commit; the
    caller commits to release the lock.
    """
    details = col(UsageEvent.details)
    source_column = details["source"].astext

    def grown(key: str) -> Any:
        return func.coalesce(func.sum(func.greatest(details[key].astext.cast(BigInteger), 0)), 0)

    _lock_scopes(session, [scope])
    with tenant_scope(scope):
        grown_bytes, grown_objects, unmeasured = session.execute(
            select(
                grown("delta_bytes"),
                grown("delta_objects"),
                func.count().filter(source_column == _UNMEASURED_WRITE),
            ).where(
                col(UsageEvent.metric) == STORAGE_METRIC,
                _scope_filter(scope),
                col(UsageEvent.emitted_at) >= listed_at,
                source_column.in_([_WRITE, _UNMEASURED_WRITE]),
            )
        ).one()
    gauge = StorageGauge(
        total_bytes=usage.total_bytes + int(grown_bytes),
        object_count=usage.object_count + int(grown_objects),
        reconciled_at=_UNRECONCILED if unmeasured else listed_at,
    )
    _record_gauge(session, scope, gauge, source=source, extra=extra)
    return gauge.total_bytes


def storage_listing_started(session: Session) -> datetime:
    """The database time a sampler listing starts, for :func:`record_storage_sample`."""
    return _database_now(session)
