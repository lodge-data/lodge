"""Read scoped input snapshots and describe materialization freshness."""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.pipelines.enums import (
    ManagedPipelineNodeType,
    ManagedPipelineRunStatus,
    ManagedPipelineTriggerType,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.read_cursors import CONSUMER_OBSERVATION_MAPPING, DataTableReadCursor
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.materialization_baseline import not_superseded_attempt
from backend.modules.ontology.tabular_mapping.sources.recovery_metadata import (
    EXACT_SOURCE_RECOVERY_MODES,
    SOURCE_RECOVERY_METADATA_KEY,
)
from backend.modules.ontology.timeseries.cache_completion import cache_completion_current

TERMINAL_MATERIALIZATION_STATUSES = frozenset({"completed", "completed_with_errors"})
#: Statuses the sweep leaves alone: built from the live head, or kept current
#: window by window by a live pipeline.
CURRENT_STATUSES = frozenset({"fresh", "live"})
#: A live pipeline's "Map into ontology" step advances its read cursor on every
#: window, including windows with no new rows. A cursor that moved within this
#: lease belongs to a live pipeline, which keeps the mapping current itself,
#: even between one live run and the next; a cursor left behind by a removed
#: or stopped pipeline goes quiet and the sweep refreshes the mapping again.
LIVE_CONSUMER_LEASE = timedelta(hours=1)
_OPEN_RUN_STATUSES = (
    ManagedPipelineRunStatus.PENDING.value,
    ManagedPipelineRunStatus.RUNNING.value,
)


def _active_mapping_rows(
    session: Session,
    *,
    project: Project,
) -> list[tuple[TabularOntologyMapping, DataTable]]:
    stmt = (
        select(TabularOntologyMapping, DataTable)
        .join(DataTable, col(TabularOntologyMapping.datatable_id) == col(DataTable.id))
        .where(col(TabularOntologyMapping.project_id) == project.id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(col(DataTable.archived_at).is_(None))
        .order_by(
            col(TabularOntologyMapping.approved_at).asc(),
            col(TabularOntologyMapping.id),
        )
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == project.tenant_id)
        stmt = stmt.where(col(DataTable.tenant_id) == project.tenant_id)
    return list(session.exec(stmt).all())


def _latest_materialization_run(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyMaterializationRun | None:
    stmt = (
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id) == mapping_id)
        .where(not_superseded_attempt())
        .order_by(
            col(TabularOntologyMaterializationRun.started_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMaterializationRun.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMaterializationRun.tenant_id) == tenant_id)
    return session.scalars(stmt).one_or_none()


def _active_mapping_snapshots(
    session: Session,
    *,
    project: Project,
) -> list[dict[str, Any]]:
    mapping_rows = _active_mapping_rows(session, project=project)
    live_cursors = _recently_advanced_cursors(
        session,
        [(mapping.id, datatable.id) for mapping, datatable in mapping_rows],
        since=utcnow() - LIVE_CONSUMER_LEASE,
    )
    live_tables = _tables_mapped_by_open_live_runs(session, project=project)
    snapshots: list[dict[str, Any]] = []
    for mapping, datatable in mapping_rows:
        latest_run = _latest_materialization_run(
            session,
            mapping_id=mapping.id,
            tenant_id=project.tenant_id,
        )
        snapshots.append(
            {
                "mapping_id": mapping.id,
                "datatable_id": datatable.id,
                "mapping_name": mapping.name,
                "datatable_name": datatable.display_name,
                "entity_type": str((mapping.mapping_config or {}).get("entity_type") or ""),
                "mapping_config": mapping.mapping_config or {},
                "mapping_approved_at": mapping.approved_at,
                "automatic_refresh_paused": mapping.automatic_refresh_paused_at is not None,
                "live_consumer": datatable.id in live_tables
                or (mapping.id, datatable.id) in live_cursors,
                "cache_complete": cache_completion_current(mapping, latest_run)
                and (
                    (mapping.mapping_config or {}).get("aggregation") != "time_series"
                    or latest_run is not None
                    and latest_run.source_transaction_id == datatable.live_transaction_id
                ),
                "datatable_row_count": int(datatable.row_count or 0),
                "live_transaction_id": datatable.live_transaction_id,
                "materialization_run_id": latest_run.id if latest_run else None,
                "materialization_status": latest_run.status if latest_run else None,
                "materialization_source_transaction_id": (
                    latest_run.source_transaction_id if latest_run else None
                ),
                "materialization_row_count": latest_run.row_count if latest_run else None,
                "materialization_failed_row_count": (
                    latest_run.failed_row_count if latest_run else None
                ),
                "materialization_started_at": latest_run.started_at if latest_run else None,
                "materialization_completed_at": latest_run.completed_at if latest_run else None,
            }
        )
    return snapshots


def _recently_advanced_cursors(
    session: Session, pairs: list[tuple[uuid.UUID, uuid.UUID]], *, since: datetime
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """(mapping, table) pairs whose live-pipeline read cursor moved since ``since``."""

    if not pairs:
        return set()
    rows = session.exec(
        select(col(DataTableReadCursor.consumer_id), col(DataTableReadCursor.datatable_id))
        .where(col(DataTableReadCursor.consumer_kind) == CONSUMER_OBSERVATION_MAPPING)
        .where(col(DataTableReadCursor.consumer_id).in_({mapping_id for mapping_id, _ in pairs}))
        .where(col(DataTableReadCursor.updated_at) >= since)
    ).all()
    return set(pairs) & {(mapping_id, datatable_id) for mapping_id, datatable_id in rows}


def _tables_mapped_by_open_live_runs(session: Session, *, project: Project) -> set[uuid.UUID]:
    """Tables an open live run produces and maps into the ontology itself.

    Covers the run's whole life: before its step first applies a table, and
    while the step waits on a long ontology build without moving its cursor.
    """

    open_live_runs_that_map = (
        select(col(ManagedPipelineRun.id))
        .join(
            ManagedPipelineRunNode, col(ManagedPipelineRunNode.run_id) == col(ManagedPipelineRun.id)
        )
        .where(col(ManagedPipelineRun.project_id) == project.id)
        .where(col(ManagedPipelineRun.trigger_reason) == ManagedPipelineTriggerType.STREAM.value)
        .where(col(ManagedPipelineRun.status).in_(_OPEN_RUN_STATUSES))
        .where(
            col(ManagedPipelineRunNode.node_type)
            == ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value
        )
    )
    asset_lists = session.exec(
        select(col(ManagedPipelineRunNode.output_assets)).where(
            col(ManagedPipelineRunNode.run_id).in_(open_live_runs_that_map)
        )
    ).all()
    tables: set[uuid.UUID] = set()
    for assets in asset_lists:
        for asset in assets or []:
            if isinstance(asset, dict) and asset.get("asset_kind") == AssetKind.DATATABLE.value:
                try:
                    tables.add(uuid.UUID(str(asset.get("asset_id"))))
                except ValueError:
                    continue
    return tables


def _snapshot_detail(snapshot: dict[str, Any], *, status: str) -> dict[str, Any]:
    source_transaction_id = snapshot["materialization_source_transaction_id"]
    live_transaction_id = snapshot["live_transaction_id"]
    return {
        "mapping_id": str(snapshot["mapping_id"]),
        "datatable_id": str(snapshot["datatable_id"]),
        "mapping_name": snapshot["mapping_name"],
        "datatable_name": snapshot["datatable_name"],
        "entity_type": snapshot["entity_type"],
        "status": status,
        "automatic_refresh_paused": bool(snapshot.get("automatic_refresh_paused")),
        "materialization_run_id": (
            str(snapshot["materialization_run_id"]) if snapshot["materialization_run_id"] else None
        ),
        "materialization_status": snapshot["materialization_status"],
        "materialization_source_transaction_id": (
            str(source_transaction_id) if source_transaction_id else None
        ),
        "live_transaction_id": str(live_transaction_id) if live_transaction_id else None,
        "materialization_row_count": snapshot["materialization_row_count"],
        "materialization_failed_row_count": snapshot["materialization_failed_row_count"],
        "datatable_row_count": snapshot["datatable_row_count"],
        "row_count_delta": (
            int(snapshot["datatable_row_count"]) - int(snapshot["materialization_row_count"] or 0)
        ),
        "materialization_completed_at": (
            snapshot["materialization_completed_at"].isoformat()
            if snapshot["materialization_completed_at"]
            else None
        ),
    }


def _freshness_status(snapshot: dict[str, Any]) -> str:
    # A live pipeline applies this mapping to each window's new rows, so a
    # table head newer than the last full build is expected, not stale. A
    # full rebuild queued here would make that pipeline wait behind it.
    # A failed latest run is the exception: the pipeline's cursor moves past
    # the window it failed on, so nothing would ever retry it. It goes through
    # the sweep's retry, with its backoff and deterministic-failure hold.
    if snapshot.get("live_consumer") and snapshot["materialization_status"] != "failed":
        return "live"
    if snapshot["materialization_run_id"] is None:
        return "never_run"
    if snapshot["materialization_status"] not in TERMINAL_MATERIALIZATION_STATUSES:
        return "not_terminal"
    if _materialization_matches_current_source(snapshot):
        if (
            snapshot["materialization_status"] == "completed_with_errors"
            and int(snapshot.get("materialization_failed_row_count") or 0) > 0
        ):
            return "row_errors"
        return "fresh" if snapshot.get("cache_complete", True) else "cache_incomplete"
    return "stale"


def _materialization_matches_current_source(snapshot: dict[str, Any]) -> bool:
    if snapshot["materialization_source_transaction_id"] == snapshot["live_transaction_id"]:
        return True
    recovery = (snapshot.get("mapping_config") or {}).get(SOURCE_RECOVERY_METADATA_KEY)
    if not isinstance(recovery, dict):
        return False
    recovery_row_count = recovery.get("row_count")
    if not isinstance(recovery_row_count, int):
        return False
    return (
        recovery.get("mode") in EXACT_SOURCE_RECOVERY_MODES
        and _optional_uuid_string(snapshot["materialization_source_transaction_id"])
        in {recovery.get("old_transaction_id"), recovery.get("source_transaction_id")}
        and recovery.get("new_transaction_id")
        == _optional_uuid_string(snapshot["live_transaction_id"])
        and recovery_row_count == int(snapshot["datatable_row_count"] or 0)
        and recovery_row_count == int(snapshot["materialization_row_count"] or 0)
    )


def _optional_uuid_string(value: Any) -> str | None:
    return str(value) if value is not None else None


def _refresh_reason(status: str) -> str:
    if status == "cache_incomplete":
        return "time_series_cache_incomplete"
    if status == "row_errors":
        return "materialization_row_errors"
    if status == "not_terminal":
        return "materialization_not_terminal"
    if status == "never_run":
        return "materialization_missing"
    return "source_transaction_changed"


def _run_detail(
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    duration_sec: float,
) -> dict[str, Any]:
    return {
        "mapping_id": str(mapping.id),
        "datatable_id": str(datatable.id),
        "mapping_name": mapping.name,
        "datatable_name": datatable.display_name,
        "run_id": str(run.id),
        "status": run.status,
        "source_transaction_id": (
            str(run.source_transaction_id) if run.source_transaction_id else None
        ),
        "live_transaction_id": (
            str(datatable.live_transaction_id) if datatable.live_transaction_id else None
        ),
        "row_count": run.row_count,
        "entity_count": run.entity_count,
        "relationship_count": run.relationship_count,
        "failed_row_count": run.failed_row_count,
        "failures": run.failures or [],
        "execution_options": dict(run.execution_options or {}),
        "duration_sec": duration_sec,
    }
