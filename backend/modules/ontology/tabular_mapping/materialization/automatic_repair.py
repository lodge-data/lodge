"""Automatic repair of failed scheduled materializations, and where it stops.

A scheduled run that fails with something a repair can change (a stale
schema pin, a row/fact identity the source row id can complete) gets one
durable successor. It stops, and says why on the failed run
(``execution_options.automatic_repair``), when:

- the failure is capacity-class (native memory, DuckDB out of memory, scratch
  capacity): another attempt on the same worker fails the same way and loads
  the database while it does, so an operator has to act;
- ``MAX_AUTOMATIC_REPAIRS`` repairs in a row have already failed on the same
  source transaction.

The freshness sweep reads the same classification and does not re-queue a
mapping whose latest run failed for capacity (``needs_operator``).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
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
from backend.modules.ontology.projection.runner import PROJECTION_TRIGGER_SCHEDULED
from backend.modules.ontology.tabular_mapping.materialization.identity_repair import (
    try_source_row_identity_repair,
)
from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
    refresh_compatible_schema_fingerprint,
    run_failed_for_stale_schema,
)

AUTOMATIC_REPAIR_REASON = "automatic_repair_after_failed_durable_run"
AUTOMATIC_REPAIR_OPTION = "automatic_repair"
#: Repairs in a row, on one source transaction, before an operator must act.
MAX_AUTOMATIC_REPAIRS = 2
#: Lower-cased fragments of the errors a worker raises when a run does not fit
#: its memory or scratch budget (``resource_budget``, ``native_store``,
#: ``native_selection``, ``scratch_reservations``, DuckDB).
_CAPACITY_MARKERS = (
    "exceeded bounded native capacity",
    "out of memory",
    "outofmemory",
    "native memory headroom",
    "memorycapacityerror",
    "reductioncapacityerror",
    "scratchreservationcapacityerror",
    "exceeds scratch capacity",
)


def capacity_failure(run: TabularOntologyMaterializationRun) -> bool:
    """Whether ``run`` failed because it did not fit the worker's budget."""

    texts = [str(run.error or "")] + [
        str(failure.get("error") or "")
        for failure in run.failures or []
        if isinstance(failure, dict)
    ]
    return any(marker in text.lower() for text in texts for marker in _CAPACITY_MARKERS)


def consecutive_automatic_repairs(
    session: Session, *, mapping_id: uuid.UUID, source_transaction_id: uuid.UUID | None
) -> int:
    """Automatic repairs in the current failure streak on this source, newest first."""

    runs = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id) == mapping_id)
        .where(
            col(TabularOntologyMaterializationRun.source_transaction_id) == source_transaction_id
        )
        .order_by(col(TabularOntologyMaterializationRun.created_at).desc())
        .limit(MAX_AUTOMATIC_REPAIRS + 1)
    ).all()
    repairs = 0
    for run in runs:
        if run.status != "failed":
            break
        context = (run.execution_options or {}).get("materialization_context") or {}
        if isinstance(context, dict) and context.get("reason") == AUTOMATIC_REPAIR_REASON:
            repairs += 1
    return repairs


def _stop(
    session: Session, failed_run: TabularOntologyMaterializationRun, reason: str, repairs: int
) -> None:
    failed_run.execution_options = {
        **(failed_run.execution_options or {}),
        AUTOMATIC_REPAIR_OPTION: {
            "state": "stopped",
            "reason": reason,
            "consecutive_repairs": repairs,
            "limit": MAX_AUTOMATIC_REPAIRS,
            "stopped_at": utcnow().isoformat(),
            "operator_action": (
                "Fix the cause, then materialize the mapping manually; scheduled "
                "refreshes resume once a run completes."
            ),
        },
    }
    session.add(failed_run)
    session.flush()


def _enqueue_repaired_retry_in_scope(
    session: Session, failed_run: TabularOntologyMaterializationRun
) -> TabularOntologyMaterializationRun | None:
    options = dict(failed_run.execution_options or {})
    if options.get("trigger_kind") != PROJECTION_TRIGGER_SCHEDULED:
        return None
    mapping = session.get(TabularOntologyMapping, failed_run.mapping_id)
    datatable = session.get(DataTable, failed_run.datatable_id)
    project = session.get(Project, failed_run.project_id)
    if mapping is None or datatable is None or project is None:
        return None
    # Paused by an operator: repairing first would change the mapping's state
    # for a retry the pause refuses anyway.
    if mapping.automatic_refresh_paused_at is not None:
        return None
    if capacity_failure(failed_run):
        _stop(session, failed_run, "capacity_failure_needs_operator", 0)
        return None
    repairs = consecutive_automatic_repairs(
        session, mapping_id=mapping.id, source_transaction_id=failed_run.source_transaction_id
    )
    if repairs >= MAX_AUTOMATIC_REPAIRS:
        _stop(session, failed_run, "repair_attempts_exhausted", repairs)
        return None

    schema_repair = None
    if run_failed_for_stale_schema(failed_run):
        schema_repair = refresh_compatible_schema_fingerprint(
            session,
            mapping=mapping,
            datatable=datatable,
            tenant_id=project.tenant_id,
        )
    auto_repair = try_source_row_identity_repair(
        session,
        project=project,
        mapping=mapping,
        datatable=datatable,
        run=failed_run,
        actor_id=failed_run.actor_id,
    )
    if schema_repair is None and auto_repair is None:
        return None

    context: dict[str, Any] = {
        "source": FRESHNESS_CONTEXT_SOURCE,
        "reason": AUTOMATIC_REPAIR_REASON,
        "previous_failed_materialization_run_id": str(failed_run.id),
    }
    if schema_repair is not None:
        context["schema_repair"] = schema_repair
    if auto_repair is not None:
        context["auto_repair"] = auto_repair
    add_partition_key(session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
    return enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=datatable,
        tenant_id=project.tenant_id,
        actor_id=failed_run.actor_id,
        include_inferred_relationships=True,
        force_rebuild=True,
        trigger_kind=PROJECTION_TRIGGER_SCHEDULED,
        materialization_context=context,
    )


def enqueue_repaired_materialization_retry(
    session: Session,
    *,
    failed_run_id: uuid.UUID,
) -> TabularOntologyMaterializationRun | None:
    """Repair a failed scheduled run and create one durable successor when allowed.

    Returns ``None`` when there is nothing to repair or repair stopped; the
    caller commits either way, so a stop reason is kept on the failed run.
    Scoped to the run's tenant and restored on exit (the worker retries runs
    of every tenant in one process).
    """

    failed_run = session.get(TabularOntologyMaterializationRun, failed_run_id)
    if failed_run is None or failed_run.status != "failed":
        return None
    with tenant_scope(failed_run.tenant_id):
        return _enqueue_repaired_retry_in_scope(session, failed_run)


__all__ = [
    "AUTOMATIC_REPAIR_OPTION",
    "AUTOMATIC_REPAIR_REASON",
    "MAX_AUTOMATIC_REPAIRS",
    "capacity_failure",
    "consecutive_automatic_repairs",
    "enqueue_repaired_materialization_retry",
]
