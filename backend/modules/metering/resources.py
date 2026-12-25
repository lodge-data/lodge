"""Resource-policy admission used by HTTP and worker execution boundaries."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission, UsageBalance
from backend.modules.metering.admission import (
    AdmissionRefused,
    committed_usage,
    lock_scope,
    reserve,
)
from backend.modules.metering.balances import balance_state
from backend.modules.metering.periods import period_cutoff as _period_cutoff
from backend.modules.metering.policy import ResourcePolicy
from backend.modules.metering.write_gate import write_block

# Admission class for worker jobs whose only effect is to rebuild a cache that
# public reads are served from (cohort summary projections). It keeps every
# fail-closed check a job has (tenant must be active, allowance limits, the
# deployment scope) and the same compute_ms reservation and settlement, but
# skips the two checks that only make sense for batch work: the per-tenant
# concurrent-job ceiling, which a long data build saturates, and the database
# capacity gate, because a projection refresh only reads the database. The
# class is chosen by the worker middleware from a fixed actor allowlist, never
# from message content, so a tenant cannot route arbitrary work into it.
SERVING_JOB_KIND = "serving"

# Only derived, read-serving state qualifies. Keep this classification shared
# with worker admission so older workers cannot occupy batch slots during a roll.
SERVING_ACTORS = frozenset(
    {
        "refresh_summary_projection",
        "refresh_read_cache_project",
        "refresh_property_facet_summary_actor",
    }
)

# What one worker delivery reserves before it runs. Settlement records the
# measured wall and CPU time afterwards.
WORKER_ATTEMPT_QUANTITIES: dict[str, int] = {"compute_ms": 1, "cpu_ms": 0}

_CAPACITY_METRICS = frozenset({"storage_bytes", "database_bytes"})
_WORKER_CAPACITY_METRICS = frozenset({"database_bytes"})


def policy_state(
    session: Session, tenant_id: uuid.UUID | None
) -> tuple[ResourcePolicy | None, bool]:
    """The scope's policy and whether its tenant is active.

    A tenant that does not exist is always refused: there is nothing to attribute
    usage to. An inactive tenant is returned with ``active=False`` so the caller
    decides whether the operation is cleanup it may still run.
    """
    from backend.core.settings.store import refresh_overrides_if_stale

    refresh_overrides_if_stale(session)
    if tenant_id is None:
        return policy_from_settings(settings.deployment_resource_limits), True
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise AdmissionRefused("api_calls", "tenant_unavailable")
    raw = (tenant.settings_json or {}).get("resources")
    policy = policy_from_settings(
        raw if raw is not None else settings.default_tenant_resource_limits
    )
    return policy, tenant.status == "active"


#: Admission kinds a read-only tenant may not start: batch work, model
#: inference and Azure ML model runs spend compute. Requests are gated by method and route in the
#: HTTP middleware; collaboration connections and read-cache refreshes serve
#: reads.
WRITE_GATED_KINDS = frozenset({"job", "inference", "model_run"})


def _refuse_if_write_blocked(session: Session, tenant_id: uuid.UUID | None, kind: str) -> None:
    if kind in WRITE_GATED_KINDS:
        block = write_block(session, tenant_id)
        if block is not None:
            raise AdmissionRefused("compute_ms", block)


# The deleted tenant whose stored data this context is removing, if any.
_CLEANUP_TENANT: ContextVar[uuid.UUID | None] = ContextVar("metering_cleanup_tenant", default=None)


@contextmanager
def tenant_cleanup(tenant_id: uuid.UUID) -> Iterator[None]:
    """Admit, without refusing, a deleted tenant's operations while its data is removed.

    A purge removes the files and Iceberg tables of a tenant that is already
    inactive and may be over an allowance. Its operations are still counted
    and its storage gauges still move, but neither state refuses them. Other
    tenants' operations in the same context are admitted as usual.
    """
    token = _CLEANUP_TENANT.set(tenant_id)
    try:
        yield
    finally:
        _CLEANUP_TENANT.reset(token)


def in_tenant_cleanup(tenant_id: uuid.UUID | None) -> bool:
    return tenant_id is not None and tenant_id == _CLEANUP_TENANT.get()


def resource_policy(
    session: Session, tenant_id: uuid.UUID | None, *, allow_inactive: bool = False
) -> ResourcePolicy | None:
    policy, active = policy_state(session, tenant_id)
    if not active and not allow_inactive and not in_tenant_cleanup(tenant_id):
        raise AdmissionRefused("api_calls", "tenant_unavailable")
    return policy


def policy_from_settings(raw) -> ResourcePolicy | None:
    if raw is not None:
        return ResourcePolicy.model_validate(raw)
    return ResourcePolicy() if settings.metering_enabled else None


def admit_resources(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    quantities: dict[str, int],
    operation_id: uuid.UUID,
    kind: str,
    enforce: bool = True,
    check_concurrency: bool = True,
) -> list[UsageAdmission]:
    """Reserve ``quantities``; ``check_concurrency=False`` when the ceiling was
    already enforced elsewhere (HTTP requests count in-flight work in Redis)."""
    policy = resource_policy(session, tenant_id, allow_inactive=not enforce)
    if enforce:
        _refuse_if_write_blocked(session, tenant_id, kind)
    if policy is None:
        return []
    if kind == "job" and enforce:
        _assert_capacity_available(session, tenant_id=tenant_id, policy=policy)
    # The wide lock serialises check-then-act against a concurrency ceiling
    # or an allowance. A policy with neither for these quantities only writes
    # ledger rows, which need no shared lock.
    concurrency = _concurrency_ceiling(policy, kind) if check_concurrency else None
    if enforce and (
        concurrency is not None
        or any(
            allowance.metric in quantities and not (allowance.billed and tenant_id is not None)
            for allowance in policy.allowances
        )
    ):
        lock_scope(session, tenant_id, "resources")
    now = datetime.now(timezone.utc)
    if enforce:
        _refuse_over_limit(
            session,
            tenant_id=tenant_id,
            policy=policy,
            quantities=quantities,
            kind=kind,
            concurrency=concurrency,
            now=now,
        )
    return [
        reserve(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            metric=metric,
            quantity=quantity,
            limit=None,
            since=_period_cutoff("total", now),
            operation_id=operation_id,
            details={"kind": kind},
        )
        for metric, quantity in sorted(quantities.items())
    ]


def _concurrency_ceiling(policy: ResourcePolicy, kind: str) -> int | None:
    # "serving" is the reserved admission class of work that keeps a public
    # read answerable (see SERVING_JOB_KIND). It is metered and counted like a
    # job but is not queued behind the tenant's batch-job ceiling.
    if kind == "request":
        return policy.max_concurrent_requests
    if kind == "job":
        return policy.max_concurrent_jobs
    if kind == "connection":
        return policy.max_concurrent_connections
    return None


def _refuse_over_limit(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    policy: ResourcePolicy,
    quantities: dict[str, int],
    kind: str,
    concurrency: int | None,
    now: datetime,
) -> None:
    """Raise ``AdmissionRefused`` when a ceiling or an allowance is used up."""
    primary = (
        "api_calls"
        if kind == "request"
        else "realtime_connection_ms"
        if kind == "connection"
        else "compute_ms"
    )
    if concurrency is not None:
        active = (
            active_batch_jobs(session, tenant_id)
            if kind == "job"
            else balance_state(session, tenant_id, primary, "lodge").active
        )
        if active >= concurrency:
            raise AdmissionRefused(primary, "concurrency_exhausted")
    for allowance in policy.allowances:
        # A priced tenant allowance admits past its limit; the invoice bills the
        # excess. Nothing invoices the deployment, so its ceiling stays hard.
        if allowance.metric not in quantities or (allowance.billed and tenant_id is not None):
            continue
        used, pending = committed_usage(
            session,
            tenant_id=tenant_id,
            metric=allowance.metric,
            since=_period_cutoff(allowance.period, now),
        )
        if (
            used + pending >= allowance.limit
            or used + pending + quantities[allowance.metric] > allowance.limit
        ):
            raise AdmissionRefused(allowance.metric, policy.exhausted_reason)


def worker_admission_refusal(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    quantities: dict[str, int],
    kind: str,
) -> AdmissionRefused | None:
    """Why ``admit_scoped_resources`` would refuse this worker job now, or None.

    A read, not a reservation: it takes no lock and writes nothing, so the
    answer can be stale by the time the job is delivered. Callers use it to
    stop ordering work ahead of a job that metering would only defer (the
    materialization fair turn); the real admission still decides under its
    lock.
    """
    for scope in _admission_scopes(tenant_id):
        try:
            policy = resource_policy(session, scope)
            _refuse_if_write_blocked(session, scope, kind)
            if policy is None:
                continue
            if kind == "job":
                _assert_capacity_available(session, tenant_id=scope, policy=policy)
            _refuse_over_limit(
                session,
                tenant_id=scope,
                policy=policy,
                quantities=quantities,
                kind=kind,
                concurrency=_concurrency_ceiling(policy, kind),
                now=datetime.now(timezone.utc),
            )
        except AdmissionRefused as refused:
            return refused
    return None


def active_batch_jobs(session: Session, tenant_id: uuid.UUID | None) -> int:
    """Serving refreshes and nested operations consume usage, not batch slots.

    Legacy reservations without a class remain counted until reconciled.
    """
    kind = UsageAdmission.details["kind"].astext
    actor = UsageAdmission.details["actor"].astext
    return int(
        session.exec(
            select(func.count())
            .select_from(UsageAdmission)
            .where(
                UsageAdmission.tenant_id == tenant_id,
                UsageAdmission.metric == "compute_ms",
                UsageAdmission.payer == "lodge",
                col(UsageAdmission.actual).is_(None),
                # Proven-stopped worker attempts still hold their uncertain
                # usage commitment, but no longer occupy an execution slot.
                UsageAdmission.details["concurrency_released"].astext.is_distinct_from("true"),
                (kind == "job") | kind.is_(None),
                actor.not_in(SERVING_ACTORS) | actor.is_(None),
            )
        ).one()
    )


def _assert_capacity_available(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    policy: ResourcePolicy,
) -> None:
    """Refuse new worker jobs after a sampled physical capacity is exhausted.

    A missing gauge fails closed when a capacity allowance is configured. It
    is unsafe to start bulk materialization or ingestion when Lodge cannot
    prove the tenant still has database headroom. Object-storage writers use
    their own exact, write-scoped capacity admission.
    """
    from backend.modules.metering import latest_usage

    for allowance in policy.allowances:
        if allowance.metric not in _WORKER_CAPACITY_METRICS or (
            allowance.billed and tenant_id is not None
        ):
            continue
        used = latest_usage(session, tenant_id=tenant_id, metric=allowance.metric)
        if used is None:
            raise AdmissionRefused(allowance.metric, "usage_unavailable")
        if used >= allowance.limit:
            raise AdmissionRefused(allowance.metric, policy.exhausted_reason)


def _admission_scopes(tenant_id: uuid.UUID | None) -> list[uuid.UUID | None]:
    """The deployment scope, then the tenant's: the fixed admission lock order."""
    return [None, tenant_id] if tenant_id is not None else [None]


def scoped_operation_ids(
    operation_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> dict[uuid.UUID | None, uuid.UUID]:
    """Each admission scope's own operation id for one scoped operation."""
    return {
        scope: uuid.uuid5(operation_id, str(scope or "deployment"))
        for scope in _admission_scopes(tenant_id)
    }


def admit_scoped_resources(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    quantities: dict[str, int],
    operation_id: uuid.UUID,
    kind: str,
    enforce: bool = True,
) -> list[UsageAdmission]:
    """Reserve deployment and tenant capacity atomically, in fixed lock order."""
    rows = []
    with session.begin_nested():
        for scope, scoped_id in scoped_operation_ids(operation_id, tenant_id).items():
            rows.extend(
                admit_resources(
                    session,
                    tenant_id=scope,
                    project_id=project_id,
                    quantities=quantities,
                    operation_id=scoped_id,
                    kind=kind,
                    enforce=enforce,
                )
            )
    return rows


def resource_status(session: Session, tenant_id: uuid.UUID | None) -> list[dict[str, object]]:
    policy = resource_policy(session, tenant_id, allow_inactive=True)
    now = datetime.now(timezone.utc)
    result: list[dict[str, object]] = []
    configured: dict[tuple[str, str], int | None] = (
        {(a.metric, a.period): a.limit for a in policy.allowances} if policy else {}
    )
    from backend.modules.metering import latest_usage

    capacity_used = {
        metric: latest_usage(session, tenant_id=tenant_id, metric=metric)
        for metric in _CAPACITY_METRICS
    }
    for metric, used in capacity_used.items():
        if (used is not None or policy is not None) and not any(
            key[0] == metric for key in configured
        ):
            configured[(metric, "total")] = None
    recorded = session.exec(
        select(UsageBalance.metric).where(
            UsageBalance.scope == str(tenant_id or "deployment"), UsageBalance.payer == "lodge"
        )
    ).all()
    for metric in recorded:
        if metric != "ai_cost_microusd" and not any(key[0] == metric for key in configured):
            configured[(metric, "monthly")] = None
    for (metric, period), limit in configured.items():
        if metric in _CAPACITY_METRICS:
            used = capacity_used[metric]
            pending = 0
        else:
            used, pending = committed_usage(
                session, tenant_id=tenant_id, metric=metric, since=_period_cutoff(period, now)
            )
        result.append(
            {
                "metric": metric,
                "period": period,
                "limit": limit,
                "used": used,
                "pending": pending,
                "remaining": None
                if used is None or limit is None
                else max(0, limit - used - pending),
            }
        )
    return result
