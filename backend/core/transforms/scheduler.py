"""Transform scheduling.

Two trigger types share one tick:

1. **Cron**: a transform with a non-null ``schedule_cron`` runs
   when ``next_run_after(last_run_at) <= now``. First run (when
   ``last_run_at`` is NULL) fires immediately.

2. **Upstream materialization**: a transform with
   ``auto_rerun_on_upstream=True`` runs whenever ANY of its
   declared inputs has a ``asset_materializations`` row newer
   than ``last_run_at``. The emit pipeline lands those
   rows on every successful upstream run, so the scheduler
   sees the freshness signal automatically.

The two triggers are independent — a transform may opt into
either, both, or neither. A row that fires for both reasons
in the same tick still runs exactly once (the dispatch list is
deduplicated).

Per-row dispatch is **SAVEPOINT-isolated**: a failing transform
(syntax error, runtime exception, missing input) doesn't block
the rest of the queue from running. The failure is logged and
``last_run_at`` is NOT stamped, so the next tick re-tries.

Rationale for "next tick re-tries" vs. "back-off + abandon":

- Transform failures are usually environmental (upstream
  table dropped, sandbox OOM, network blip in the Python
  runner) — a retry on the next tick is cheap and often
  succeeds.
- A persistent failure (operator wrote a broken SELECT) keeps
  re-trying every tick. That's noisy in logs but matches the
  caller's intent: "run this whenever the cron says so." The
  noise is the operator-visible signal that something needs
  fixing — silently giving up would hide the problem.
- Per-transform max-failures + auto-pause could be added later
  if the noise becomes a real concern. For v1 the simpler
  policy is the right tradeoff.

Per-tick cap to keep the scheduler responsive in tenants with
hundreds of transforms; the next tick picks up the remainder.

A scheduled run acts for the person who last saved the transform. Before each
run the scheduler checks that this person can still edit it. When they cannot
(they left the project, lost the role, were deactivated or deleted), the
transform's triggers are turned off instead of run, and the tick reports it so
the caller can audit it. Anyone who can edit the transform can turn its
schedule on again, and it then runs for them.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import NamedTuple

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.transforms.input_resolution import query_connector_id_for_entry
from backend.models.access.users import User
from backend.models.assets.materializations import AssetMaterialization
from backend.models.assets.versions import AssetVersion
from backend.models.connectors.configs import ConnectorConfig
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind

logger = logging.getLogger(__name__)


# Per-tick cap. Real-world tenants have a handful to a few dozen
# transforms; the cap is mainly a safety rail against runaway
# fan-out scenarios (e.g. a programmatic create that mistakenly
# generates 100k transforms).
_MAX_TRANSFORMS_PER_TICK = 500


class StoppedSchedule(NamedTuple):
    """Triggers turned off because the person they ran for lost access."""

    transform_id: uuid.UUID
    project_id: uuid.UUID
    responsible_user_id: uuid.UUID | None
    schedule_cron: str | None
    auto_rerun_on_upstream: bool


class SchedulerResult(NamedTuple):
    """Tick outcome — used by the scheduled-task wrapper for
    audit-event payloads + the admin SLO panel."""

    scanned: int
    cron_due: int
    upstream_due: int
    dispatched: int
    failed: int
    truncated: bool
    stopped: tuple[StoppedSchedule, ...] = ()


def _responsible_user_id(session: Session, transform: Transform) -> uuid.UUID | None:
    """The person who last saved the transform, else the one who created it.

    Every create and edit records a version with its author, so whoever turned
    the schedule on or last changed the code answers for the runs.
    """
    last_saved_by = session.scalars(
        select(AssetVersion.created_by)
        .where(col(AssetVersion.asset_kind) == AssetKind.TRANSFORM.value)
        .where(col(AssetVersion.asset_id) == transform.id)
        .where(col(AssetVersion.created_by).is_not(None))
        .order_by(col(AssetVersion.version_number).desc())
        .limit(1)
    ).first()
    return last_saved_by or transform.created_by


def _can_still_run_for(session: Session, transform: Transform, user_id: uuid.UUID | None) -> bool:
    """Whether this person is active and may still edit transforms in the project."""
    if user_id is None:
        return False
    person = session.get(User, user_id)
    if person is None or not person.is_active:
        return False
    authz = resolve_project_authz(session, transform.project_id, person)
    return authz is not None and authz.can(Capability.TRANSFORM_WRITE)


def _stop_schedule(
    session: Session, transform: Transform, user_id: uuid.UUID | None
) -> StoppedSchedule:
    stopped = StoppedSchedule(
        transform_id=transform.id,
        project_id=transform.project_id,
        responsible_user_id=user_id,
        schedule_cron=transform.schedule_cron,
        auto_rerun_on_upstream=transform.auto_rerun_on_upstream,
    )
    transform.schedule_cron = None
    transform.auto_rerun_on_upstream = False
    session.add(transform)
    session.flush()
    logger.warning(
        "transform %s schedule turned off: user %s can no longer edit it", transform.id, user_id
    )
    return stopped


def _is_cron_due(cron: str, last_run_at: datetime | None, now: datetime) -> bool:
    """``last_run_at == None`` → first run, fire immediately.
    Otherwise: compute the next firing AFTER ``last_run_at`` and
    compare against ``now``. Past + ``<= now`` means a cron tick
    has elapsed since the last run."""
    if last_run_at is None:
        return True
    try:
        from croniter import croniter  # type: ignore[import-untyped]
    except ImportError:  # pragma: no cover — required dep
        return False
    # Defensive tz-coercion. ``last_run_at`` SHOULD always be
    # tz-aware (model declares ``DateTime(timezone=True)``), but
    # a legacy row written before that declaration shipped — or
    # a non-UTC psycopg session — could return naive. Coerce to
    # UTC so croniter + the comparison both stay in one frame.
    if last_run_at.tzinfo is None:
        last_run_at = last_run_at.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        it = croniter(cron, last_run_at)
        next_fire = it.get_next(datetime)
    except (ValueError, TypeError) as exc:
        # A bad cron expression slipped past _validate_schedule_cron
        # (model-layer validator). Don't fire; log so an operator
        # sees the malformed row.
        logger.warning(
            "transform schedule_cron=%r failed to parse: %s",
            cron,
            exc,
        )
        return False
    # croniter returns tz-aware when the input is tz-aware; if a
    # future croniter version drops that contract, normalize.
    if next_fire.tzinfo is None:
        next_fire = next_fire.replace(tzinfo=timezone.utc)
    return next_fire <= now


def _as_utc_aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _has_fresh_upstream(
    session: Session,
    transform: Transform,
    now: datetime,
) -> bool:
    """True if any declared input has a materialization newer
    than ``transform.last_run_at`` — or if ``last_run_at`` is
    NULL and the transform has any inputs that have ever
    materialized (treats first-time auto-rerun as eligible).

    Validates each input's ``kind`` through the canonical
    :class:`AssetKind` enum before passing to the materialization
    query — defense-in-depth against a hand-edited
    ``transform.inputs`` JSONB containing an unrecognized kind
    that would otherwise filter against an arbitrary string and
    pick up unrelated rows."""
    if not transform.inputs:
        return False
    input_ids: list[uuid.UUID] = []
    input_kinds: set[str] = set()
    for entry in transform.inputs:
        if not isinstance(entry, dict):
            continue
        connector_id = query_connector_id_for_entry(entry)
        if connector_id is not None:
            connector = session.get(ConnectorConfig, connector_id)
            last_sync_at = (
                _as_utc_aware(connector.last_sync_at)
                if connector is not None and connector.last_sync_at is not None
                else None
            )
            last_run_at = (
                _as_utc_aware(transform.last_run_at) if transform.last_run_at is not None else None
            )
            if (
                connector is not None
                and connector.project_id == transform.project_id
                and last_sync_at is not None
                and (last_run_at is None or last_sync_at > last_run_at)
            ):
                return True
            continue
        kind_raw = entry.get("kind")
        if not isinstance(kind_raw, str):
            continue
        # Allowlist via the AssetKind enum so an unknown kind
        # can't slip into the SQL filter and match coincidental
        # rows of a future asset_kind.
        try:
            kind = AssetKind(kind_raw)
        except ValueError:
            logger.warning(
                "transform %s input has unrecognized kind=%r; "
                "ignoring for upstream-freshness check",
                transform.id,
                kind_raw,
            )
            continue
        try:
            input_ids.append(uuid.UUID(str(entry.get("id"))))
            input_kinds.add(kind.value)
        except (TypeError, ValueError):
            continue
    if not input_ids:
        return False

    stmt = (
        select(func.count())
        .select_from(AssetMaterialization)
        .where(col(AssetMaterialization.asset_id).in_(input_ids))
        .where(col(AssetMaterialization.asset_kind).in_(input_kinds))
    )
    if transform.last_run_at is not None:
        stmt = stmt.where(col(AssetMaterialization.emitted_at) > transform.last_run_at)
    # Tenant scope mirrors the rest of the codebase: NULL
    # tenant rows match each other.
    if transform.tenant_id is None:
        stmt = stmt.where(col(AssetMaterialization.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetMaterialization.tenant_id) == transform.tenant_id)
    count = session.execute(stmt).scalar_one()
    return count > 0


def _dispatch_one(session: Session, transform: Transform) -> bool:
    """Run one transform inside its own SAVEPOINT. Returns True
    on success, False on failure (the caller logs + counts)."""
    # Lazy import to avoid a circular at module load time
    # (executors import lineage which doesn't import scheduler,
    # but keeping these lazy is consistent with the executor
    # cross-references throughout this package).
    from backend.core.transforms.execution.python import execute_python_transform
    from backend.core.transforms.execution.sql import execute_sql_transform

    nested = session.begin_nested()
    try:
        if transform.kind == TransformKind.SQL.value:
            execute_sql_transform(session, transform)
        elif transform.kind == TransformKind.PYTHON.value:
            execute_python_transform(session, transform)
        else:
            # Defense-in-depth — the CHECK constraint already
            # restricts new kinds to {sql, python}. A future
            # migration that adds a new kind without an executor
            # would land here. Skip + log rather than crash.
            logger.info(
                "transform %s kind=%r has no scheduler-supported executor; skipping",
                transform.id,
                transform.kind,
            )
            nested.rollback()
            return False
        nested.commit()
        return True
    except Exception:  # noqa: BLE001
        nested.rollback()
        logger.exception("scheduled transform %s dispatch failed", transform.id)
        return False


def dispatch_due_transforms(session: Session, now: datetime | None = None) -> SchedulerResult:
    """One tick of the transform scheduler. The caller commits.

    Loads every non-archived transform that has at least one
    trigger configured (cron OR auto_rerun_on_upstream),
    decides which are due, and dispatches each one.
    """
    if now is None:
        now = datetime.now(timezone.utc)

    # Note: there's no project-liveness JOIN because Project
    # currently has no soft-delete column — when a project is
    # deleted, its transforms cascade out and never reach this
    # query. If Project later adopts ``ArchiveMixin``, add a
    # join here.
    stmt = (
        select(Transform)
        .where(col(Transform.archived_at).is_(None))
        .where(main_owned_clause(Transform))
        .where(
            (col(Transform.schedule_cron).is_not(None))
            | (col(Transform.auto_rerun_on_upstream).is_(True))
        )
        .order_by(col(Transform.id))  # deterministic order for tests
        .limit(_MAX_TRANSFORMS_PER_TICK + 1)
    )
    rows = list(session.scalars(stmt))
    truncated = len(rows) > _MAX_TRANSFORMS_PER_TICK
    if truncated:
        rows = rows[:_MAX_TRANSFORMS_PER_TICK]

    cron_due = 0
    upstream_due = 0
    dispatched = 0
    failed = 0
    stopped: list[StoppedSchedule] = []
    for t in rows:
        # Evaluate both triggers independently so the metrics
        # accurately attribute the cause of every dispatch.
        # The dedup happens at the dispatch gate, not here —
        # a transform that satisfies both runs once but counts
        # toward both cron_due and upstream_due so the admin
        # SLO panel can answer "why did this run?" correctly.
        cron_hit = t.schedule_cron is not None and _is_cron_due(t.schedule_cron, t.last_run_at, now)
        upstream_hit = t.auto_rerun_on_upstream and _has_fresh_upstream(session, t, now)
        if cron_hit:
            cron_due += 1
        if upstream_hit:
            upstream_due += 1
        if not (cron_hit or upstream_hit):
            continue

        responsible = _responsible_user_id(session, t)
        if not _can_still_run_for(session, t, responsible):
            stopped.append(_stop_schedule(session, t, responsible))
            continue

        if _dispatch_one(session, t):
            dispatched += 1
        else:
            failed += 1

    logger.info(
        "transform scheduler tick: scanned=%d cron_due=%d upstream_due=%d "
        "dispatched=%d failed=%d stopped=%d truncated=%s",
        len(rows),
        cron_due,
        upstream_due,
        dispatched,
        failed,
        len(stopped),
        truncated,
    )
    return SchedulerResult(
        scanned=len(rows),
        cron_due=cron_due,
        upstream_due=upstream_due,
        dispatched=dispatched,
        failed=failed,
        truncated=truncated,
        stopped=tuple(stopped),
    )


__all__ = [
    "SchedulerResult",
    "StoppedSchedule",
    "dispatch_due_transforms",
]
