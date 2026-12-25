"""Freshness checks and repair for active tabular ontology materializations."""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.asset_graph.assets.tabular_ontology import TABULAR_ONTOLOGY_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_baseline import FRESHNESS_CONTEXT_SOURCE
from backend.modules.ontology.projection.materialization_deterministic_failure import (
    deterministic_failure_hold,
    released_by_input_approval,
)
from backend.modules.ontology.projection.materialization_run_cancellation import (
    MaterializationRefreshPaused,
)
from backend.modules.ontology.projection.runner import (
    PROJECTION_TRIGGER_SCHEDULED,
)
from backend.modules.ontology.tabular_mapping.lineage import (
    current_reference_ids,
    mapping_dependency_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.automatic_repair import (
    capacity_failure,
)
from backend.modules.ontology.tabular_mapping.materialization.dependency_order import (
    dependency_ordered_mapping_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.freshness_overview import (
    project_active_mapping_materialization_freshness,
)
from backend.modules.ontology.tabular_mapping.materialization.freshness_snapshots import (
    CURRENT_STATUSES,
    TERMINAL_MATERIALIZATION_STATUSES,
    _active_mapping_snapshots,
    _freshness_status,
    _refresh_reason,
    _run_detail,
    _snapshot_detail,
)
from backend.modules.ontology.tabular_mapping.materialization.identity_repair import (
    try_source_row_identity_repair,
)
from backend.modules.ontology.tabular_mapping.materialization.prediction_policy import (
    is_prediction_mapping,
    prediction_table_ids,
    waiting_dependents,
)
from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
    refresh_compatible_schema_fingerprint,
    run_failed_for_stale_schema,
)

#: A run that failed on the SAME source transaction will fail the same way
#: again until something changes. The scheduled refresh retries it, but
#: with a doubling wait -- 15 min, 30, 60 ... up to a day -- rather than on
#: every tick: a mapping whose target mapping is inactive was being queued
#: and failed 96 times a day. A new source transaction resets the wait.
FAILED_RETRY_BASE = timedelta(minutes=15)

FAILED_RETRY_CAP = timedelta(hours=24)
logger = logging.getLogger(__name__)


def _plan_project_tabular_materialization_refresh_in_scope(
    session: Session,
    *,
    project: Project,
    max_details: int = 100,
    max_mappings: int | None = None,
) -> dict[str, Any]:
    """Return stale active mappings in dependency-safe refresh order."""

    snapshots = _active_mapping_snapshots(session, project=project)
    stale = [snapshot for snapshot in snapshots if _freshness_status(snapshot) == "stale"]
    row_errors = [snapshot for snapshot in snapshots if _freshness_status(snapshot) == "row_errors"]
    prediction_tables = prediction_table_ids(
        session, project=project, table_ids={snapshot["datatable_id"] for snapshot in snapshots}
    )
    held = [
        snapshot
        for snapshot in snapshots
        if _freshness_status(snapshot) not in CURRENT_STATUSES
        and (
            snapshot["datatable_id"] in prediction_tables
            or is_prediction_mapping(snapshot["mapping_config"])
        )
    ]
    unfresh = [
        snapshot for snapshot in snapshots if _freshness_status(snapshot) not in CURRENT_STATUSES
    ]
    # An operator paused these: no repair, retry or refresh until resumed.
    paused = [snapshot for snapshot in unfresh if snapshot.get("automatic_refresh_paused")]
    pending = [snapshot for snapshot in unfresh if not snapshot.get("automatic_refresh_paused")]
    reference_snapshots = snapshots if held else pending
    references = current_reference_ids(
        session,
        [
            stored_id
            for snapshot in reference_snapshots
            for stored_id in mapping_dependency_ids(snapshot["mapping_config"])
        ],
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    held_ids = {snapshot["mapping_id"] for snapshot in held}
    dependent_ids = waiting_dependents(snapshots, held_ids, references) if held_ids else set()
    refreshable = [
        snapshot for snapshot in pending if snapshot["mapping_id"] not in held_ids | dependent_ids
    ]
    ordered_ids, cycle_mapping_ids = dependency_ordered_mapping_ids(refreshable, references)
    refreshable_by_id = {snapshot["mapping_id"]: snapshot for snapshot in refreshable}
    ordered = [
        refreshable_by_id[mapping_id]
        for mapping_id in ordered_ids
        if mapping_id in refreshable_by_id
    ]
    if max_mappings is not None:
        ordered = ordered[: max(0, max_mappings)]

    details = [
        _snapshot_detail(snapshot, status=_freshness_status(snapshot))
        for snapshot in ordered[: max(0, max_details)]
    ]
    return {
        "active_mappings_scanned": len(snapshots),
        "stale_mappings": len(stale),
        "row_error_mappings": len(row_errors),
        "prediction_mappings_not_auto_refreshed": len(held),
        "prediction_mapping_ids_not_auto_refreshed": [str(row["mapping_id"]) for row in held],
        "paused_mappings_not_auto_refreshed": len(paused),
        "paused_mapping_ids_not_auto_refreshed": [str(row["mapping_id"]) for row in paused],
        "dependent_mapping_ids_waiting_for_prediction": [
            str(row["mapping_id"]) for row in pending if row["mapping_id"] in dependent_ids
        ],
        "refreshable_mappings": len(ordered),
        "target_mapping_ids": [str(snapshot["mapping_id"]) for snapshot in ordered],
        "details": details,
        "details_truncated": max(len(ordered) - len(details), 0),
        "dependency_cycle_mapping_ids": [str(mapping_id) for mapping_id in cycle_mapping_ids],
    }


def plan_project_tabular_materialization_refresh(
    session: Session,
    *,
    project: Project,
    max_details: int = 100,
    max_mappings: int | None = None,
) -> dict[str, Any]:
    """Scoped to the tenant it works for and restored on exit: the scheduled
    sweep walks every tenant's projects in one process, and a stamp that
    stays behind would misfile the next tenant's work."""
    with tenant_scope(project.tenant_id):
        return _plan_project_tabular_materialization_refresh_in_scope(
            session, project=project, max_details=max_details, max_mappings=max_mappings
        )


def failed_retry_due_at(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    source_transaction_id: uuid.UUID | None,
) -> tuple[int, datetime | None]:
    """How many runs in a row failed on this source, and when the next try
    is due (``None`` when nothing failed). The streak is the leading run of
    failures over the mapping's runs for that transaction, newest first."""

    stmt = (
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id) == mapping_id)
        .where(
            col(TabularOntologyMaterializationRun.source_transaction_id) == source_transaction_id
        )
        .order_by(col(TabularOntologyMaterializationRun.created_at).desc())
        .limit(12)
    )
    streak = 0
    latest_failed_at: datetime | None = None
    for run in session.exec(stmt).all():
        if run.status != "failed":
            break
        streak += 1
        if latest_failed_at is None:
            latest_failed_at = run.created_at
    if streak == 0 or latest_failed_at is None:
        return 0, None
    wait = min(FAILED_RETRY_BASE * (2 ** (streak - 1)), FAILED_RETRY_CAP)
    if latest_failed_at.tzinfo is None:
        latest_failed_at = latest_failed_at.replace(tzinfo=timezone.utc)
    return streak, latest_failed_at + wait


def _failed_retry_backoff(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    previous_run: TabularOntologyMaterializationRun,
) -> dict[str, Any] | None:
    """The hold on a mapping whose last failure nothing repaired, while it lasts."""

    streak, due_at = failed_retry_due_at(
        session,
        mapping_id=mapping.id,
        source_transaction_id=previous_run.source_transaction_id,
    )
    if due_at is None or due_at <= datetime.now(timezone.utc):
        return None
    return {
        "mapping_id": str(mapping.id),
        "status": "backoff",
        "consecutive_failures": streak,
        "next_retry_at": due_at.isoformat(),
    }


def _refresh_stale_tabular_materializations_in_scope(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    max_details: int = 100,
    max_mappings: int | None = None,
) -> dict[str, Any]:
    """Queue stale mappings as durable runs, isolating each enqueue transaction."""

    before = plan_project_tabular_materialization_refresh(
        session,
        project=project,
        max_details=max_details,
        max_mappings=max_mappings,
    )
    queued: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    detail_by_mapping_id = {detail["mapping_id"]: detail for detail in before["details"]}
    for raw_mapping_id in before["target_mapping_ids"]:
        mapping_id = uuid.UUID(raw_mapping_id)
        started = time.perf_counter()
        mapping = session.get(TabularOntologyMapping, mapping_id)
        datatable = session.get(DataTable, mapping.datatable_id) if mapping is not None else None
        if mapping is None or datatable is None:
            failure = {
                "mapping_id": str(mapping_id),
                "status": "error",
                "reason": "mapping or datatable disappeared before refresh",
                "duration_sec": round(time.perf_counter() - started, 3),
            }
            failures.append(failure)
            queued.append(failure)
            session.rollback()
            continue
        # The output may have become a model prediction after planning. Never
        # bypass the model pipeline's snapshot and identity checks on refresh.
        if is_prediction_mapping(mapping.mapping_config or {}) or prediction_table_ids(
            session, project=project, table_ids={datatable.id}
        ):
            queued.append(
                {
                    "mapping_id": str(mapping_id),
                    "status": "needs_operator",
                    "reason": "model_prediction_requires_explicit_run",
                }
            )
            continue
        try:
            detail = detail_by_mapping_id.get(raw_mapping_id, {})
            previous_run_id = detail.get("materialization_run_id")
            previous_run = (
                session.get(TabularOntologyMaterializationRun, uuid.UUID(previous_run_id))
                if isinstance(previous_run_id, str)
                else None
            )
            auto_repair = None
            schema_repair = None
            # Another attempt fails the same way: a capacity failure loads the
            # database while it does (automatic_repair), and a configuration
            # failure repeats on every source transaction until the mapping
            # changes (the doubling backoff below resets on each new one). An
            # operator has to act; the repairs below must not run first.
            hold_reason = (
                "capacity_failure"
                if previous_run is not None
                and previous_run.status == "failed"
                and capacity_failure(previous_run)
                else deterministic_failure_hold(previous_run, mapping)
            )
            if hold_reason is not None:
                queued.append(
                    {
                        "mapping_id": str(mapping.id),
                        "status": "needs_operator",
                        "reason": hold_reason,
                        "previous_materialization_run_id": previous_run_id,
                        "duration_sec": round(time.perf_counter() - started, 3),
                    }
                )
                continue
            with session.begin_nested():
                if previous_run is not None and run_failed_for_stale_schema(previous_run):
                    schema_repair = refresh_compatible_schema_fingerprint(
                        session,
                        mapping=mapping,
                        datatable=datatable,
                        tenant_id=project.tenant_id,
                    )
                if previous_run is not None and _run_has_unresolved_errors(previous_run):
                    auto_repair = try_source_row_identity_repair(
                        session,
                        project=project,
                        mapping=mapping,
                        datatable=datatable,
                        run=previous_run,
                        actor_id=actor_id,
                    )
                # A failure a repair just changed (a stale schema pin, row
                # identities the source can now supply, an access approval
                # that released an unapproved-input hold) is retried at once,
                # since the retry is not the same attempt. A failure with
                # nothing repaired waits, doubling each time: a contract the
                # mapping cannot satisfy (a relationship to a deleted target
                # mapping) fails identically until someone edits it, and was
                # re-queued every sweep for weeks when its one recorded
                # failure was read as a row error to repair.
                backoff = (
                    _failed_retry_backoff(session, mapping=mapping, previous_run=previous_run)
                    if schema_repair is None
                    and auto_repair is None
                    and not released_by_input_approval(previous_run)
                    and previous_run is not None
                    and previous_run.status == "failed"
                    and detail.get("status") == "not_terminal"
                    else None
                )
                if backoff is not None:
                    backoff["previous_materialization_run_id"] = previous_run_id
                    backoff["duration_sec"] = round(time.perf_counter() - started, 3)
                    queued.append(backoff)
                    continue
                context = {
                    "source": FRESHNESS_CONTEXT_SOURCE,
                    "reason": _refresh_reason(str(detail.get("status") or "")),
                    "previous_materialization_run_id": previous_run_id,
                    "previous_source_transaction_id": detail.get(
                        "materialization_source_transaction_id"
                    ),
                    "live_transaction_id": detail.get("live_transaction_id"),
                }
                if schema_repair is not None:
                    context["schema_repair"] = schema_repair
                if auto_repair is not None:
                    context["auto_repair"] = auto_repair
                add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
                run = enqueue_materialization_run(
                    session,
                    mapping=mapping,
                    datatable=datatable,
                    tenant_id=project.tenant_id,
                    actor_id=actor_id,
                    # Refresh the output under the request that produced it; the
                    # certified baseline decides between skip, delta and full.
                    include_inferred_relationships=_inferred_relationships_of_output(
                        session, mapping.id
                    ),
                    cache_repair_only=detail.get("status") == "cache_incomplete",
                    trigger_kind=PROJECTION_TRIGGER_SCHEDULED,
                    materialization_context=context,
                )
            row = _run_detail(
                mapping=mapping,
                datatable=datatable,
                run=run,
                duration_sec=round(time.perf_counter() - started, 3),
            )
            if auto_repair is not None:
                row["auto_repair"] = auto_repair
            if schema_repair is not None:
                row["schema_repair"] = schema_repair
            session.commit()
            from backend.workers.tabular_materialization import (
                enqueue_tabular_materialization_run,
            )

            try:
                enqueue_tabular_materialization_run(str(run.id))
            except Exception:
                # The queued row and dispatch reservation are durable. The
                # recovery sweep re-offers it after dispatch_expires_at.
                logger.exception(
                    "scheduled materialization %s broker offer failed; recovery will retry",
                    run.id,
                )
            queued.append(row)
        except MaterializationRefreshPaused as exc:
            session.rollback()
            queued.append(
                {"mapping_id": str(mapping_id), "status": "needs_operator", "reason": str(exc)}
            )
        except Exception as exc:  # pragma: no cover - operator resilience
            session.rollback()
            failure = {
                "mapping_id": str(mapping.id),
                "datatable_id": str(datatable.id),
                "mapping_name": mapping.name,
                "datatable_name": datatable.display_name,
                "status": "error",
                "reason": str(exc),
                "duration_sec": round(time.perf_counter() - started, 3),
            }
            failures.append(failure)
            queued.append(failure)

    after = project_active_mapping_materialization_freshness(
        session,
        project=project,
        max_details=max_details,
    )
    held = sum(1 for row in queued if row.get("status") in {"backoff", "needs_operator"})
    return {
        "status": "queued" if not failures else "queued_with_errors",
        "before": before,
        "queued_mappings": len(queued) - len(failures) - held,
        "backoff_mappings": sum(1 for row in queued if row.get("status") == "backoff"),
        "needs_operator_mappings": sum(
            1 for row in queued if row.get("status") == "needs_operator"
        ),
        "refreshed_mappings": 0,
        "failures": failures,
        "mappings": queued,
        "after": after,
    }


def refresh_stale_tabular_materializations(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
    max_details: int = 100,
    max_mappings: int | None = None,
) -> dict[str, Any]:
    """Scoped to the tenant it works for and restored on exit: the scheduled
    sweep walks every tenant's projects in one process, and a stamp that
    stays behind would misfile the next tenant's work."""
    with tenant_scope(project.tenant_id):
        return _refresh_stale_tabular_materializations_in_scope(
            session,
            project=project,
            actor_id=actor_id,
            max_details=max_details,
            max_mappings=max_mappings,
        )


def _inferred_relationships_of_output(session: Session, mapping_id: uuid.UUID) -> bool:
    """Whether the mapping's latest completed output includes inferred relationships.

    A mapping that never completed gets them, as scheduled refreshes always did.
    """

    run = TabularOntologyMaterializationRun
    options = session.exec(
        select(col(run.execution_options))
        .where(col(run.mapping_id) == mapping_id, col(run.status) == "completed")
        .order_by(col(run.started_at).desc(), col(run.id).desc())
        .limit(1)
    ).first()
    return True if options is None else bool(options.get("include_inferred_relationships"))


def _run_has_unresolved_errors(run: TabularOntologyMaterializationRun) -> bool:
    return run.status not in TERMINAL_MATERIALIZATION_STATUSES or int(run.failed_row_count or 0) > 0


__all__ = [
    "TERMINAL_MATERIALIZATION_STATUSES",
    "plan_project_tabular_materialization_refresh",
    "project_active_mapping_materialization_freshness",
    "refresh_stale_tabular_materializations",
]
