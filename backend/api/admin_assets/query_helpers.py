"""Read/query helpers for admin asset registry routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import HTTPException, status
from sqlalchemy import and_, case, func, or_
from sqlmodel import col, select

from backend.api.admin_assets.schemas import (
    AssetGraphExecutionGroup,
    AssetGraphExecutionRow,
    AssetGraphExecutionSummary,
    PartitionShape,
)
from backend.models.assets.edges import AssetEdge
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.assets.materialization_policies import (
    AssetMaterializationPolicy,
    AssetMaterializationPolicyRead,
)
from backend.models.assets.materializations import AssetMaterialization
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.workspaces.network_mappings import NetworkMapping
from backend.modules.asset_graph import (
    AssetNotFoundError,
    DynamicPartitionsSpec,
    get_asset,
)
from backend.modules.asset_graph.core.downstream_policy import (
    DOWNSTREAM_POLICIES,
    DOWNSTREAM_POLICY_IMMEDIATE,
    DOWNSTREAM_POLICY_MANUAL,
)
from backend.modules.assets import AssetKind, get_kind, model_for

# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------


_ASSET_KEY_PREVIEW_MAX_LEN = 64


def _safe_asset_key_preview(value: str) -> str:
    """Sanitize an attacker-supplied ``asset_key`` before embedding
    it in a 404 detail. The detail surfaces in admin UI / audit
    log channels; ``repr()`` neutralises quotes but does not strip
    ANSI escape sequences or other non-printable Unicode that
    could render as styled text in a terminal-based log viewer."""
    cleaned = "".join(c if c.isprintable() else "?" for c in value)
    if len(cleaned) > _ASSET_KEY_PREVIEW_MAX_LEN:
        cleaned = cleaned[:_ASSET_KEY_PREVIEW_MAX_LEN] + "..."
    return cleaned


def _describe_partitions(partitions: Any) -> PartitionShape:
    """Render the runtime partition spec into a stable JSON shape.
    The asset_graph runtime distinguishes :class:`DynamicPartitionsSpec`
    (per-entity, key set in DB) from :class:`PartitionSpec` (time-based,
    enumerable from a window). The UI cares about kind + name; deeper
    structure (cron, intervals) lands in a future endpoint when the
    UI grows a partition explorer."""
    if partitions is None:
        return PartitionShape(kind="none")
    if isinstance(partitions, DynamicPartitionsSpec):
        return PartitionShape(kind="dynamic", name=partitions.name)
    # Static / time-based: report kind only. Today no concrete
    # @asset registers one of these, so the branch is defensive —
    # returning ``name=None`` keeps the UI from surfacing an
    # internal Python class name (``HourlyPartitionSpec``) that
    # the admin can't act on. When the first static-partitioned
    # asset ships, this function should learn to extract the
    # human-meaningful identifier (e.g. cron expression).
    return PartitionShape(kind="static", name=None)


def _sla_minutes(value: Optional[timedelta]) -> Optional[int]:
    if value is None:
        return None
    return max(1, int(value.total_seconds() // 60))


def _policy_read(
    *,
    asset_key: str,
    default_sla: Optional[timedelta],
    row: Optional[AssetMaterializationPolicy],
) -> AssetMaterializationPolicyRead:
    default_minutes = _sla_minutes(default_sla)
    if row is None:
        return AssetMaterializationPolicyRead(
            asset_key=asset_key,
            enabled=True,
            default_freshness_sla_minutes=default_minutes,
            freshness_sla_minutes=None,
            effective_freshness_sla_minutes=default_minutes,
            downstream_policy=None,
            effective_downstream_policy=DOWNSTREAM_POLICY_IMMEDIATE,
        )
    effective_minutes = (
        row.freshness_sla_minutes if row.freshness_sla_minutes is not None else default_minutes
    )
    downstream_policy = (
        row.downstream_policy if row.downstream_policy in DOWNSTREAM_POLICIES else None
    )
    effective_downstream_policy = (
        DOWNSTREAM_POLICY_MANUAL
        if not row.enabled
        else downstream_policy or DOWNSTREAM_POLICY_IMMEDIATE
    )
    return AssetMaterializationPolicyRead(
        id=row.id,
        asset_key=asset_key,
        enabled=row.enabled,
        default_freshness_sla_minutes=default_minutes,
        freshness_sla_minutes=row.freshness_sla_minutes,
        effective_freshness_sla_minutes=effective_minutes if row.enabled else None,
        downstream_policy=downstream_policy,
        effective_downstream_policy=effective_downstream_policy,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


# Mapping from asset_graph key → lineage AssetKind value. The two
# namespaces are independent today (asset_graph uses dotted keys
# like "document.chunks"; lineage uses StrEnum values like
# "document"). Assets that record their own materialization events
# are listed here so the admin asset graph can show recent writes.
# Unmapped keys → empty result (no materializations).
_KEY_TO_LINEAGE_KIND: dict[str, str] = {
    "network_mapping": "network_mapping",
    "network_graph_projection": "network_graph_projection",
    "tabular_ontology": "tabular_ontology_mapping",
}

_LINEAGE_KIND_TO_REPAIR_ASSET_KEY: dict[AssetKind, str] = {
    AssetKind.NETWORK_MAPPING: "network_mapping",
    AssetKind.NETWORK_GRAPH_PROJECTION: "network_graph_projection",
}


def _utc_dt(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _verify_project_scope(
    session: Any,
    *,
    project_id: Optional[uuid.UUID],
    tenant_id: Optional[uuid.UUID],
) -> None:
    if project_id is None:
        return
    project = session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="project not found")
    if tenant_id is not None and project.tenant_id is not None and project.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="project is outside the active tenant scope",
        )


def _partition_scope_model(spec: DynamicPartitionsSpec) -> type[Any]:
    if spec.name == "documents":
        return Document
    if spec.name == "datatables":
        return DataTable
    if spec.name == "network_mappings":
        return NetworkMapping
    if spec.name == "tabular_ontology_mappings":
        return TabularOntologyMapping
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"dynamic partition dimension {spec.name!r} does not support scoped backfill",
    )


def _row_tenant_id(session: Any, row: Any) -> Optional[uuid.UUID]:
    direct = getattr(row, "tenant_id", None)
    if direct is not None:
        return direct
    project_id = getattr(row, "project_id", None)
    if project_id is None:
        return None
    project = session.get(Project, project_id)
    return project.tenant_id if project is not None else None


def _hydrate_asset_labels(
    session: Any,
    refs: set[tuple[AssetKind, uuid.UUID]],
) -> dict[tuple[AssetKind, uuid.UUID], tuple[Optional[str], Optional[uuid.UUID]]]:
    hydrated: dict[tuple[AssetKind, uuid.UUID], tuple[Optional[str], Optional[uuid.UUID]]] = {}
    for kind in {kind for kind, _ in refs}:
        ids = [asset_id for ref_kind, asset_id in refs if ref_kind == kind]
        if not ids:
            continue
        model = model_for(kind)
        info = get_kind(kind)
        stmt = select(model).where(col(getattr(model, "id")).in_(ids))
        for row in session.exec(stmt).all():
            hydrated[(kind, getattr(row, "id"))] = (
                str(getattr(row, info.name_column)),
                getattr(row, "project_id", None),
            )
    return hydrated


def _repair_asset_key(kind: AssetKind) -> Optional[str]:
    key = _LINEAGE_KIND_TO_REPAIR_ASSET_KEY.get(kind)
    if key is None:
        return None
    try:
        get_asset(key)
    except AssetNotFoundError:
        return None
    return key


def _execution_row(row: AssetGraphExecution) -> AssetGraphExecutionRow:
    return AssetGraphExecutionRow(
        id=row.id,
        tenant_id=row.tenant_id,
        asset_key=row.asset_key,
        partition_key=row.partition_key,
        source=row.source,
        status=row.status,
        attempts=row.attempts,
        max_attempts=row.max_attempts,
        next_attempt_at=row.next_attempt_at,
        dead_lettered_at=row.dead_lettered_at,
        last_error=row.last_error,
        last_started_at=row.last_started_at,
        last_finished_at=row.last_finished_at,
        created_at=row.created_at,
        retryable=row.status
        in {
            AssetGraphExecutionStatus.QUEUED,
            AssetGraphExecutionStatus.DEAD_LETTER,
            AssetGraphExecutionStatus.CANCELLED,
        },
        cancellable=row.status
        in {AssetGraphExecutionStatus.QUEUED, AssetGraphExecutionStatus.RUNNING},
        stage=row.stage,
        rows_processed=row.rows_processed,
        rows_total=row.rows_total,
        active_stage_started_at=row.active_stage_started_at,
        active_stage_heartbeat_at=row.active_stage_heartbeat_at,
        telemetry=dict(row.telemetry or {}),
    )


def asset_graph_execution_summary(
    session: Any,
    *,
    tenant_id: Optional[uuid.UUID],
    queue_only: bool,
    now: datetime,
    group_limit: int = 200,
) -> AssetGraphExecutionSummary:
    base_filters: list[Any] = []
    if tenant_id is None:
        base_filters.append(col(AssetGraphExecution.tenant_id).is_(None))
    else:
        base_filters.append(col(AssetGraphExecution.tenant_id) == tenant_id)
    if queue_only:
        base_filters.append(
            col(AssetGraphExecution.status).in_(
                [
                    AssetGraphExecutionStatus.QUEUED,
                    AssetGraphExecutionStatus.RUNNING,
                    AssetGraphExecutionStatus.DEAD_LETTER,
                    AssetGraphExecutionStatus.CANCELLED,
                ]
            )
        )

    def _filtered(stmt: Any) -> Any:
        for clause in base_filters:
            stmt = stmt.where(clause)
        return stmt

    retryable_statuses = [
        AssetGraphExecutionStatus.QUEUED,
        AssetGraphExecutionStatus.DEAD_LETTER,
        AssetGraphExecutionStatus.CANCELLED,
    ]
    cancellable_statuses = [
        AssetGraphExecutionStatus.QUEUED,
        AssetGraphExecutionStatus.RUNNING,
        AssetGraphExecutionStatus.DEAD_LETTER,
    ]
    summary_row = session.execute(
        _filtered(
            select(  # type: ignore[call-overload]
                func.count().label("matching_total"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                and_(
                                    col(AssetGraphExecution.status)
                                    == AssetGraphExecutionStatus.QUEUED,
                                    col(AssetGraphExecution.next_attempt_at) <= now,
                                ),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("due_count"),
                func.coalesce(
                    func.sum(
                        case(
                            (col(AssetGraphExecution.status).in_(retryable_statuses), 1),
                            else_=0,
                        )
                    ),
                    0,
                ).label("retryable_count"),
                func.coalesce(
                    func.sum(
                        case(
                            (col(AssetGraphExecution.status).in_(cancellable_statuses), 1),
                            else_=0,
                        )
                    ),
                    0,
                ).label("cancellable_count"),
                func.min(
                    case(
                        (
                            col(AssetGraphExecution.status) == AssetGraphExecutionStatus.QUEUED,
                            col(AssetGraphExecution.created_at),
                        ),
                        else_=None,
                    )
                ).label("oldest_queued_at"),
                func.min(
                    case(
                        (
                            and_(
                                col(AssetGraphExecution.status) == AssetGraphExecutionStatus.QUEUED,
                                col(AssetGraphExecution.next_attempt_at) <= now,
                            ),
                            col(AssetGraphExecution.next_attempt_at),
                        ),
                        else_=None,
                    )
                ).label("oldest_due_at"),
                func.min(
                    case(
                        (
                            col(AssetGraphExecution.status) == AssetGraphExecutionStatus.RUNNING,
                            col(AssetGraphExecution.last_started_at),
                        ),
                        else_=None,
                    )
                ).label("oldest_running_started_at"),
                func.max(col(AssetGraphExecution.updated_at)).label("newest_updated_at"),
            )
        )
    ).one()

    status_counts = {
        status_name: int(count)
        for status_name, count in session.execute(
            _filtered(
                select(
                    col(AssetGraphExecution.status),
                    func.count(),
                ).group_by(col(AssetGraphExecution.status))
            )
        ).all()
    }

    group_stmt = (
        select(  # type: ignore[call-overload]
            col(AssetGraphExecution.asset_key),
            col(AssetGraphExecution.source),
            col(AssetGraphExecution.status),
            func.count().label("count"),
            func.min(col(AssetGraphExecution.created_at)).label("oldest_created_at"),
            func.min(col(AssetGraphExecution.next_attempt_at)).label("oldest_next_attempt_at"),
            func.min(col(AssetGraphExecution.last_started_at)).label("oldest_running_started_at"),
            func.max(col(AssetGraphExecution.updated_at)).label("newest_updated_at"),
        )
        .group_by(
            col(AssetGraphExecution.asset_key),
            col(AssetGraphExecution.source),
            col(AssetGraphExecution.status),
        )
        .order_by(func.count().desc(), col(AssetGraphExecution.asset_key).asc())
        .limit(group_limit + 1)
    )
    group_rows = session.execute(_filtered(group_stmt)).all()
    visible_groups = group_rows[:group_limit]

    return AssetGraphExecutionSummary(
        matching_total=int(summary_row.matching_total or 0),
        status_counts=status_counts,
        due_count=int(summary_row.due_count or 0),
        retryable_count=int(summary_row.retryable_count or 0),
        cancellable_count=int(summary_row.cancellable_count or 0),
        oldest_queued_at=summary_row.oldest_queued_at,
        oldest_due_at=summary_row.oldest_due_at,
        oldest_running_started_at=summary_row.oldest_running_started_at,
        newest_updated_at=summary_row.newest_updated_at,
        groups=[
            AssetGraphExecutionGroup(
                asset_key=row.asset_key,
                source=row.source,
                status=row.status,
                count=int(row.count),
                oldest_created_at=row.oldest_created_at,
                oldest_next_attempt_at=row.oldest_next_attempt_at,
                oldest_running_started_at=row.oldest_running_started_at,
                newest_updated_at=row.newest_updated_at,
            )
            for row in visible_groups
        ],
        groups_truncated=len(group_rows) > group_limit,
    )


def _stale_downstream_count(session: Any, *, tenant_id: Optional[uuid.UUID]) -> int:
    mat = AssetMaterialization.__table__.c  # type: ignore[attr-defined]
    edge = AssetEdge.__table__.c  # type: ignore[attr-defined]
    latest_stmt = select(  # type: ignore[call-overload]
        mat.asset_kind.label("asset_kind"),
        mat.asset_id.label("asset_id"),
        func.max(mat.emitted_at).label("latest_emitted_at"),
    ).group_by(mat.asset_kind, mat.asset_id)
    if tenant_id is None:
        latest_stmt = latest_stmt.where(mat.tenant_id.is_(None))
    else:
        latest_stmt = latest_stmt.where(mat.tenant_id == tenant_id)
    latest = latest_stmt.subquery()
    upstream_latest = latest.alias("upstream_latest")
    downstream_latest = latest.alias("downstream_latest")
    stmt = (
        select(  # type: ignore[call-overload]
            edge.downstream_kind,
            edge.downstream_id,
        )
        .join(
            upstream_latest,
            and_(
                upstream_latest.c.asset_kind == edge.upstream_kind,
                upstream_latest.c.asset_id == edge.upstream_id,
            ),
        )
        .outerjoin(
            downstream_latest,
            and_(
                downstream_latest.c.asset_kind == edge.downstream_kind,
                downstream_latest.c.asset_id == edge.downstream_id,
            ),
        )
        .where(
            or_(
                downstream_latest.c.latest_emitted_at.is_(None),
                upstream_latest.c.latest_emitted_at > downstream_latest.c.latest_emitted_at,
            )
        )
    )
    if tenant_id is None:
        stmt = stmt.where(edge.tenant_id.is_(None))
    else:
        stmt = stmt.where(edge.tenant_id == tenant_id)
    stale_nodes = stmt.distinct().subquery()
    return int(session.scalar(select(func.count()).select_from(stale_nodes)) or 0)
