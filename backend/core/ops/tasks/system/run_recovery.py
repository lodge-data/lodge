"""The one recovery sweep for every subsystem that has adopted the run contract.

The scheduler runs it every few seconds on its own thread
(``backend.workers.run_dispatch_loop``), outside the periodic-task tick. It
replaces ``tabular_materialization_recovery_1m``,
``project_branch_run_recovery_1m``, ``ontology_extraction_recovery_1m``,
``entity_resolution_recovery_1m`` and the managed-pipeline nudge -- one at a
time, as each subsystem adopts the shared contract.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.runtime.recovery import sweep_runs
from backend.modules.files.upload_run_kind import UPLOAD_RUN_KIND
from backend.modules.managed_pipelines.function_preview_run_kind import FUNCTION_PREVIEW_RUN_KIND
from backend.modules.modeling.bundle_job_kind import MODEL_BUNDLE_JOB_RUN_KIND
from backend.modules.modeling.publication_access import publications_active
from backend.modules.modeling.qualification_runtime import MODEL_QUALIFICATION_RUN_KIND
from backend.modules.ontology.operations.execution_run_kind import (
    OPERATION_EXECUTION_RUN_KIND,
)

# This tuple is the production source of truth. New adopters add their kind
# here explicitly so recovery never depends on process import order.
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
from backend.modules.ontology.tabular_mapping.purge_run_kind import MAPPING_PURGE_RUN_KIND
from backend.modules.permissions.data_access.aggregate_run_kind import AGGREGATE_RUN_KIND
from backend.modules.project_branches.compaction_run_kind import COMPACTION_RUN_KIND
from backend.modules.project_branches.run_kind import BRANCH_RUN_KIND
from backend.modules.projects.deletion_run_kind import DELETION_RUN_KIND
from backend.modules.projects.tenant_reassignment_run_kind import (
    TENANT_REASSIGNMENT_RUN_KIND,
)
from backend.modules.tenants.data_export_run_kind import TENANT_DATA_EXPORT_RUN_KIND

ADOPTED_RUN_KINDS = (
    UPLOAD_RUN_KIND,
    FUNCTION_PREVIEW_RUN_KIND,
    AGGREGATE_RUN_KIND,
    DELETION_RUN_KIND,
    MATERIALIZATION_RUN_KIND,
    PROPERTY_INDEX_RUN_KIND,
    MAPPING_PURGE_RUN_KIND,
    BRANCH_RUN_KIND,
    OPERATION_EXECUTION_RUN_KIND,
    TENANT_REASSIGNMENT_RUN_KIND,
    COMPACTION_RUN_KIND,
    MODEL_QUALIFICATION_RUN_KIND,
    MODEL_BUNDLE_JOB_RUN_KIND,
    TENANT_DATA_EXPORT_RUN_KIND,
)

logger = logging.getLogger(__name__)


def run_scheduled_run_recovery(session: Session) -> int:
    """Sweep every explicitly adopted run kind. Return the action count."""

    qualifications_active = publications_active(session)
    kinds = tuple(
        kind
        for kind in ADOPTED_RUN_KINDS
        if qualifications_active or kind is not MODEL_QUALIFICATION_RUN_KIND
    )
    outcomes = sweep_runs(session, kinds=kinds)
    actions = sum(outcome.actions for outcome in outcomes)
    from backend.modules.ontology.operations.execution_reconciliation import (
        reconcile_operation_executions,
    )

    actions += reconcile_operation_executions(session)
    from backend.modules.tenants.data_export_runs import (
        finalize_stale_data_export_cancellations,
    )

    actions += finalize_stale_data_export_cancellations(session)
    from backend.modules.modeling.qualification_jobs import finalize_qualification_cancellations

    if qualifications_active:
        actions += finalize_qualification_cancellations(session)
    for outcome in outcomes:
        if outcome.actions or outcome.scope_failures or outcome.dispatch_failures:
            logger.info(
                "run recovery %s: %d stalled, %d resumed, %d dispatched, %d past deadline, "
                "%d out of attempts, %d interrupted, %d scope failures, %d dispatch failures",
                outcome.kind,
                outcome.stalled,
                outcome.unstalled,
                outcome.dispatched,
                outcome.deadline_failures,
                outcome.attempt_cap_failures,
                outcome.interrupted_failures,
                outcome.scope_failures,
                outcome.dispatch_failures,
            )
    return actions


__all__ = ["ADOPTED_RUN_KINDS", "run_scheduled_run_recovery"]
