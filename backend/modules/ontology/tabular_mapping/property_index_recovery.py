"""Recover a completed parent's exact index work without rerunning materialization."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.tabular_property_index import (
    TabularOntologyPropertyIndexRun,
)
from backend.modules.ontology.projection.materialization_baseline import (
    MaterializationRebuildConflict,
)
from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
    GRAPH_REFRESH_OPTION,
    validate_property_index_scope,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
from backend.modules.ontology.tabular_mapping.property_index_work import (
    certify_index_work,
    selection_count,
    validate_index_checkpoint,
    work_manifest,
)

POST_COMMIT_PROPERTY_INDEX_DISPATCHES = "post_commit_property_index_dispatches"
logger = logging.getLogger(__name__)


def recover_completed_property_index(
    session: Session, *, parent: TabularOntologyMaterializationRun, actor_id: uuid.UUID | None
) -> None:
    """Caller holds mapping admission; serialize dependency replacement with release."""
    parent = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.id) == parent.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    marker = dict((parent.execution_options or {}).get(GRAPH_REFRESH_OPTION) or {})
    if marker.get("state") == "superseded":
        raise MaterializationRebuildConflict(
            "This completed result has been superseded; its index cannot be recovered."
        )
    child = session.exec(
        select(TabularOntologyPropertyIndexRun)
        .where(
            col(TabularOntologyPropertyIndexRun.materialization_run_id) == parent.id,
            col(TabularOntologyPropertyIndexRun.is_current).is_(True),
        )
        .execution_options(populate_existing=True)
    ).one_or_none()
    from backend.modules.ontology.tabular_mapping.property_index_coverage import (
        compatible_coverage,
        coverage_inputs,
    )

    inputs = coverage_inputs(session, parent)
    if child is not None:
        try:
            validate_property_index_scope(parent, child)
        except ValueError as exc:
            raise MaterializationRebuildConflict(str(exc)) from exc
        if child.status not in {"failed", "cancelled", "completed"}:
            return
        if child.status == "completed" and compatible_coverage(session, parent, inputs):
            return
        session.refresh(child, with_for_update=True)
    try:
        manifest = work_manifest(parent)
    except ValueError as exc:
        raise MaterializationRebuildConflict(str(exc)) from exc
    resume = (
        manifest is not None
        and manifest.get("coverage_inputs") == inputs
        and child is not None
        and child.status in {"failed", "cancelled"}
    )
    if resume or (
        child is None and manifest is not None and manifest.get("coverage_inputs") == inputs
    ):
        if marker.get("state") != "waiting" or (
            child is not None and marker.get("child_run_id") != str(child.id)
        ):
            raise MaterializationRebuildConflict(
                "The completed result does not own this pending index dependency."
            )
        assert manifest is not None
        generation = uuid.UUID(manifest["generation"])
        count = selection_count(session, parent.id, generation)
        if count != manifest["entity_count"]:
            raise MaterializationRebuildConflict(
                "The certified index selection is incomplete; recovery was not queued."
            )
        if child is not None:
            try:
                validate_index_checkpoint(session, parent, child, count)
            except ValueError as exc:
                raise MaterializationRebuildConflict(str(exc)) from exc
    else:
        # A completed entity result is not typed coverage. Reconcile all accepted
        # current bindings, including unchanged entities left by earlier attempts.
        generation = uuid.uuid4()
        try:
            count = certify_index_work(
                session, parent=parent, generation=generation, rows_total=0, force_full=True
            )
        except ValueError as exc:
            raise MaterializationRebuildConflict(str(exc)) from exc
    processed = child.rows_processed if resume and child is not None else 0
    cursor = child.cursor_entity_id if resume and child is not None else None
    now = utcnow()
    replacement = TabularOntologyPropertyIndexRun(
        tenant_id=parent.tenant_id,
        project_id=parent.project_id,
        project_branch_id=parent.project_branch_id,
        mapping_id=parent.mapping_id,
        materialization_run_id=parent.id,
        replaces_run_id=child.id if child is not None else None,
        status="queued_v2",
        scratch_generation=generation,
        rows_total=count,
        work_units_total=count,
        rows_processed=processed,
        work_units_done=processed,
        cursor_entity_id=cursor,
        deadline_at=PROPERTY_INDEX_RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + PROPERTY_INDEX_RUN_KIND.dispatch_ttl,
        dispatch_count=1,
        telemetry={
            "recovery": {
                "reason": (child.status if child else "missing")
                if resume
                else "uncertified_full_coverage",
                "previous_child_run_id": str(child.id) if child else marker.get("child_run_id"),
                "requested_by": str(actor_id) if actor_id else None,
                "requested_at": now.isoformat(),
                "resumed_entities": processed,
            }
        },
    )
    if child is not None:
        child.is_current = False
        session.add(child)
        session.flush()
    session.add(replacement)
    session.flush()
    parent.execution_options = {
        **(parent.execution_options or {}),
        GRAPH_REFRESH_OPTION: {**marker, "state": "waiting", "child_run_id": str(replacement.id)},
    }
    session.add(parent)
    session.info.setdefault(POST_COMMIT_PROPERTY_INDEX_DISPATCHES, set()).add(
        (replacement.id, replacement.project_branch_id)
    )


def dispatch_recovered_property_indexes(pending: set[tuple[uuid.UUID, uuid.UUID | None]]) -> None:
    from backend.modules.ontology.tabular_mapping.property_index_runs import (
        dispatch_property_index_run,
    )

    for run_id, branch_id in pending:
        try:
            dispatch_property_index_run(run_id=run_id, project_branch_id=branch_id)
        except Exception:  # noqa: BLE001 - durable dispatch reservation is recovered by the sweep
            logger.exception(
                "property index recovery %s broker offer failed; recovery will re-dispatch", run_id
            )
