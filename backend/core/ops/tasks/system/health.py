"""Scheduled health computation task.

Iterates a bounded, project-scoped asset union, computes the canonical
health metric set via :func:`compute_asset_health`, and commits. The
worker owns its query shape so scheduled health never depends on a
request-scoped catalog helper.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.engine import RowMapping
from sqlmodel import Session, col

from backend.core.ops.audit_log import record_event
from backend.models.assets.health import AssetHealth
from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.assets.registry import gallery_visible_kinds
from backend.modules.assets.workspace_query import _kind_select_all
from backend.modules.health import compute_asset_health

logger = logging.getLogger(__name__)


# Cap per-run work so one runaway tenant can't monopolize the worker and the
# multi-table selection query does not hydrate thousands of rows the 60s
# wall-clock budget will immediately discard.
_MAX_ASSETS_PER_RUN = 500
_COMMIT_BATCH_SIZE = 25

#: Wall-clock budget for one SCHEDULED run.
#:
#: A count cap is not a time cap, and on this deployment the difference was an
#: outage. The scheduler runs every periodic task and connector dispatch inside
#: ONE tick on ONE session, so a task that takes eleven minutes is eleven
#: minutes in which no connector is dispatched and no feed updates. A 5000-asset
#: batch reached that easily at roughly an eighth of a second per asset.
#:
#: Yielding costs nothing here because this task is already resumable by
#: construction: it takes assets missing a lineage_status metric FIRST, so a
#: run that stops early simply leaves a shorter backlog for the next one, and
#: the count cap still bounds the work a single tenant can queue up.
_SCHEDULED_RUN_BUDGET_SECONDS = 60.0


def run_scheduled_health_compute(session: Session) -> None:
    """Compute a bounded health batch for visible assets.

    Emits a ``health.compute.scheduled`` audit event with the summary
    so operators can see throughput in the audit log.
    """
    missing_assets = _assets_missing_lineage_status(session, limit=_MAX_ASSETS_PER_RUN)
    assets = missing_assets
    if not assets:
        assets = _catalog_assets_for_health(session, limit=_MAX_ASSETS_PER_RUN)

    total_metrics, failed, processed = _compute_batch(
        session,
        assets,
        budget_seconds=_SCHEDULED_RUN_BUDGET_SECONDS,
        commit_every=_COMMIT_BATCH_SIZE,
    )
    session.commit()

    yielded = processed < len(assets)
    logger.info(
        "Scheduled health compute: assets=%d of %d metrics=%d failed=%d%s",
        processed,
        len(assets),
        total_metrics,
        failed,
        " (yielded on the time budget; the remainder is next run's backlog)"
        if yielded
        else "",
    )
    record_event(
        session=session,
        event_type="health.compute.scheduled",
        actor=None,
        actor_email="scheduler",
        details={
            "assets": processed,
            "assets_selected": len(assets),
            "metrics": total_metrics,
            "failed": failed,
            "yielded_on_budget": yielded,
            "selection": "missing_lineage_status" if missing_assets else "catalog_refresh",
        },
    )


def run_manual_health_compute(session: Session) -> None:
    """Compute health for the full missing backlog in one worker.

    Kept for host-side scripts and tests. The admin UI uses durable
    health-compute runs and batch actors instead.
    """
    total_assets = 0
    total_metrics = 0
    failed = 0

    while True:
        assets = _assets_missing_lineage_status(session, limit=_MAX_ASSETS_PER_RUN)
        if not assets:
            break
        metrics, batch_failed, _processed = _compute_batch(session, assets)
        session.commit()
        total_assets += len(assets)
        total_metrics += metrics
        failed += batch_failed

    logger.info(
        "Manual health compute: assets=%d metrics=%d failed=%d",
        total_assets,
        total_metrics,
        failed,
    )
    record_event(
        session=session,
        event_type="health.compute.manual",
        actor=None,
        actor_email="worker",
        details={
            "assets": total_assets,
            "metrics": total_metrics,
            "failed": failed,
            "selection": "missing_lineage_status_full",
        },
    )


def _compute_batch(
    session: Session,
    assets: Sequence[tuple[AssetDescriptor, str | None]],
    *,
    budget_seconds: float | None = None,
    commit_every: int | None = None,
) -> tuple[int, int, int]:
    """Compute health for ``assets``; returns (metrics, failed, processed).

    ``budget_seconds`` bounds a run in WALL CLOCK rather than in assets. The
    check is between assets, never inside one, so a run always leaves whole
    assets committed rather than an asset half measured. When ``commit_every``
    is set, progress is committed in bounded chunks so a worker restart never
    discards an entire scheduled batch.
    """

    total_metrics = 0
    failed = 0
    processed = 0
    deadline = None if budget_seconds is None else time.monotonic() + budget_seconds
    for descriptor, _project_name in assets:
        if deadline is not None and time.monotonic() >= deadline:
            break
        written = compute_asset_health(session, descriptor, tenant_id=descriptor.tenant_id)
        if written == 0:
            failed += 1
        total_metrics += written
        processed += 1
        if commit_every and processed % commit_every == 0:
            session.commit()
    return total_metrics, failed, processed


def _assets_missing_lineage_status(
    session: Session,
    *,
    limit: int,
    offset: int = 0,
) -> list[tuple[AssetDescriptor, str | None]]:
    """Return visible project assets without a lineage_status metric.

    The old scheduled task repeatedly listed the first catalog page and
    could report success while never reaching the unknown rows shown in
    Admin -> Asset Health. This query mirrors the catalog union but adds
    a NOT EXISTS check against asset_health so the worker spends its
    first budget on assets the dashboard still considers uncomputed.
    """
    info_list = tuple(info for info in gallery_visible_kinds() if info.is_project_scoped)
    if not info_list:
        return []

    unioned = sa.union_all(*(_kind_select_all(info) for info in info_list)).subquery(
        "health_missing_assets"
    )

    health_exists = (
        sa.select(sa.literal(1))
        .where(col(AssetHealth.asset_kind) == unioned.c.kind)
        .where(col(AssetHealth.asset_id) == unioned.c.id)
        .where(col(AssetHealth.metric_name) == "lineage_status")
        .where(
            sa.or_(
                col(AssetHealth.tenant_id) == unioned.c.tenant_id,
                col(AssetHealth.tenant_id).is_(None),
            )
        )
        .select_from(AssetHealth)
        .exists()
    )
    stmt = (
        sa.select(unioned)
        .where(unioned.c.archived_at.is_(None))
        .where(~health_exists)
        .order_by(sa.asc(unioned.c.updated_at), sa.asc(unioned.c.id))
        .limit(limit)
        .offset(offset)
    )
    return _asset_descriptors_from_rows(session.execute(stmt).mappings().all())


def _catalog_assets_for_health(
    session: Session,
    *,
    limit: int,
    offset: int = 0,
) -> list[tuple[AssetDescriptor, str | None]]:
    """Return a deterministic health-refresh batch across project assets."""
    info_list = tuple(info for info in gallery_visible_kinds() if info.is_project_scoped)
    if not info_list:
        return []

    unioned = sa.union_all(*(_kind_select_all(info) for info in info_list)).subquery(
        "health_catalog_assets"
    )
    stmt = (
        sa.select(unioned)
        .where(unioned.c.archived_at.is_(None))
        .order_by(sa.asc(unioned.c.updated_at), sa.asc(unioned.c.id))
        .limit(limit)
        .offset(offset)
    )
    return _asset_descriptors_from_rows(session.execute(stmt).mappings().all())


def _asset_descriptors_from_rows(
    rows: Sequence[RowMapping],
) -> list[tuple[AssetDescriptor, str | None]]:
    out: list[tuple[AssetDescriptor, str | None]] = []
    for raw in rows:
        row = dict(raw)
        row["tags"] = []
        row["last_materialized_at"] = None
        row["staleness"] = None
        row["quality_status"] = "no_rules"
        row["thumbnail"] = None
        out.append((AssetDescriptor.model_validate(row), None))
    return out
