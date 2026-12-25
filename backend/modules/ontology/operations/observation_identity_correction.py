"""Worker-backed ontology operation for correcting persisted observation identity."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Any

from sqlalchemy.engine import Connection, Engine
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.core.runtime import RunLeaseLost, report_progress
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operation_progress import (
    OPERATION_PROGRESS_CANCELLED,
    OPERATION_PROGRESS_COMPLETED,
    OPERATION_PROGRESS_FAILED,
)
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.operation_progress import OperationProgressReporter
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.execution_run_kind import (
    OPERATION_EXECUTION_RUN_KIND,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key

logger = logging.getLogger(__name__)

OPERATION_KIND = "observation_identity_correction"


class ObservationIdentityCorrectionCancelled(Exception):
    """Raised at a safe checkpoint so the worker transaction rolls back."""


def enqueue_observation_identity_correction(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    """Validate the asserted correction before handing it to the shared worker."""
    inputs = _inputs(run.parameters)
    _assert_source_datatable_reference(run, inputs["datatable_id"])
    _assert_target_matches_current_identity(
        session,
        run=run,
        target=target,
        datatable_id=inputs["datatable_id"],
        mapping_id=inputs["mapping_id"],
        expected_current_identity=inputs["expected_current_identity"],
    )
    return {
        "adapter": OPERATION_KIND,
        "handed_off": True,
        "target_entity_id": str(target.id),
        "datatable_id": str(inputs["datatable_id"]),
        "mapping_id": str(inputs["mapping_id"]),
        "expected_row_count": inputs["expected_row_count"],
    }


def execute_observation_identity_correction(session: Session, *, run_id: uuid.UUID) -> None:
    """Apply one evidence-preserving correction atomically with its run outcome."""
    from backend.modules.ontology.observations.identity_corrections import (
        correct_observation_identity,
    )
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event
    from backend.modules.ontology.operations.run_scope import load_operation_run

    run = load_operation_run(session, run_id)
    if run is None or run.status != "executing":
        return
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    target = session.get(Entity, run.target_entity_id)
    engine = _engine(session)
    reporter = OperationProgressReporter(
        engine,
        operation_kind=OPERATION_KIND,
        operation_id=run.id,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        project_branch_id=run.project_branch_id,
    )
    execution = session.exec(
        select(OntologyOperationExecution).where(
            col(OntologyOperationExecution.operation_run_id) == run.id
        )
    ).one()
    lease_token = execution.lease_token
    if lease_token is None:
        raise RuntimeError("observation correction execution has no active lease")
    checkpoint_count = int(execution.work_units_done or 0)

    def cancel_check() -> None:
        session.refresh(run, attribute_names=["cancel_requested_at", "status"])
        if run.cancel_requested_at is not None or run.status == "cancelled":
            raise ObservationIdentityCorrectionCancelled

    def progress(stage: str, _completed: int | None, _total: int | None) -> None:
        nonlocal checkpoint_count
        cancel_check()
        checkpoint_count += 1
        report_progress(
            OPERATION_EXECUTION_RUN_KIND,
            execution.id,
            lease_token=lease_token,
            done=checkpoint_count,
            stage=stage,
            values={
                "checkpoint": {
                    "stage": stage,
                    "completed": _completed,
                    "total": _total,
                }
            },
            session_factory=lambda: _progress_session(engine),
        )
        reporter.stage(stage)

    try:
        if operation_type is None or target is None:
            raise OperationValidationError("Operation type or target is unavailable")
        inputs = _inputs(run.parameters)
        _assert_source_datatable_reference(run, inputs["datatable_id"])
        _assert_target_matches_current_identity(
            session,
            run=run,
            target=target,
            datatable_id=inputs["datatable_id"],
            mapping_id=inputs["mapping_id"],
            expected_current_identity=inputs["expected_current_identity"],
        )
        result = correct_observation_identity(
            session,
            project_id=run.project_id,
            datatable_id=inputs["datatable_id"],
            mapping_id=inputs["mapping_id"],
            source_match=inputs["source_match"],
            expected_current_identity=inputs["expected_current_identity"],
            corrected_identity=inputs["corrected_identity"],
            expected_row_count=inputs["expected_row_count"],
            reason=inputs["reason"],
            actor_id=run.executed_by,
            progress_callback=progress,
            cancellation_check=cancel_check,
        )
        corrected_entity_id = _entity_for_identity(
            session,
            run=run,
            datatable_id=result.datatable_id,
            mapping_id=result.mapping_id,
            identity=result.corrected_identity,
        )
        # Close the last cooperative-cancellation window after all correction
        # phases but before the operation is marked successful. The surrounding
        # worker transaction still owns every domain write, so cancellation here
        # rolls the replacement source transaction and rematerialization back.
        cancel_check()
        run.result = {
            **dict(run.result or {}),
            OPERATION_KIND: {
                **asdict(result),
                "transaction_id": str(result.transaction_id),
                "datatable_id": str(result.datatable_id),
                "mapping_id": str(result.mapping_id),
                "corrected_entity_id": (
                    str(corrected_entity_id) if corrected_entity_id is not None else None
                ),
            },
        }
        _finish(session, run, "succeeded", None)
        _record_event(session, run, "succeeded", actor_id=run.executed_by, payload=run.result)
        _emit_outcome(session, run, "succeeded", actor_id=run.executed_by)
    except RunLeaseLost:
        session.rollback()
        raise
    except ObservationIdentityCorrectionCancelled:
        session.rollback()
        terminal_run = load_operation_run(session, run_id)
        if terminal_run is None:
            return
        _finish(session, terminal_run, "cancelled", None)
        _record_event(session, terminal_run, "cancelled", actor_id=terminal_run.executed_by)
        _emit_outcome(session, terminal_run, "cancelled", actor_id=terminal_run.executed_by)
    except Exception as exc:  # noqa: BLE001 - full error is project-authorized audit data
        logger.exception("Observation identity correction failed for run %s", run_id)
        session.rollback()
        terminal_run = load_operation_run(session, run_id)
        if terminal_run is None:
            return
        _finish(session, terminal_run, "failed", str(exc))
        _record_event(
            session,
            terminal_run,
            "failed",
            actor_id=terminal_run.executed_by,
            payload={"error": str(exc)},
        )
        _emit_outcome(
            session,
            terminal_run,
            "failed",
            actor_id=terminal_run.executed_by,
            error_kind=type(exc).__name__,
        )


def _inputs(parameters: dict[str, Any] | None) -> dict[str, Any]:
    values = dict(parameters or {})
    try:
        datatable_id = uuid.UUID(str(values["datatable_id"]))
        mapping_id = uuid.UUID(str(values["mapping_id"]))
        expected_row_count = int(values["expected_row_count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise OperationValidationError(
            "observation identity correction requires valid datatable_id, mapping_id, "
            "and expected_row_count parameters"
        ) from exc
    if expected_row_count <= 0:
        raise OperationValidationError("expected_row_count must be positive")
    objects: dict[str, dict[str, Any]] = {}
    for key in ("source_match", "expected_current_identity", "corrected_identity"):
        value = values.get(key)
        if not isinstance(value, dict) or not value:
            raise OperationValidationError(f"{key} must be a non-empty object")
        objects[key] = dict(value)
    reason = values.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise OperationValidationError("reason must be a non-empty string")
    if len(reason.strip()) > 2_000:
        raise OperationValidationError("reason exceeds 2000 characters")
    return {
        "datatable_id": datatable_id,
        "mapping_id": mapping_id,
        "expected_row_count": expected_row_count,
        "reason": reason,
        **objects,
    }


def _assert_target_matches_current_identity(
    session: Session,
    *,
    run: OntologyOperationRun,
    target: Entity,
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    expected_current_identity: dict[str, Any],
) -> None:
    identity_key = _row_key(datatable_id, expected_current_identity)
    contribution = session.exec(
        select(EntityTabularContribution)
        .where(col(EntityTabularContribution.project_id) == run.project_id)
        .where(col(EntityTabularContribution.tenant_id) == run.tenant_id)
        .where(owned_by_clause(EntityTabularContribution, run.project_branch_id))
        .where(col(EntityTabularContribution.datatable_id) == datatable_id)
        .where(col(EntityTabularContribution.mapping_id) == mapping_id)
        .where(col(EntityTabularContribution.row_key) == identity_key)
        .where(col(EntityTabularContribution.entity_id) == target.id)
        .where(col(EntityTabularContribution.review_status) == "accepted")
        .limit(1)
    ).first()
    if contribution is None:
        raise OperationValidationError(
            "operation target is not the currently materialized entity for "
            "expected_current_identity"
        )


def _assert_source_datatable_reference(
    run: OntologyOperationRun,
    datatable_id: uuid.UUID,
) -> None:
    for source_ref in run.source_refs or []:
        if not isinstance(source_ref, dict) or source_ref.get("kind") != "datatable":
            continue
        try:
            source_id = uuid.UUID(str(source_ref.get("id")))
        except (TypeError, ValueError):
            continue
        if source_id == datatable_id:
            return
    raise OperationValidationError(
        "observation identity correction must cite its datatable_id in source_refs"
    )


def _entity_for_identity(
    session: Session,
    *,
    run: OntologyOperationRun,
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    identity: dict[str, Any],
) -> uuid.UUID | None:
    return session.exec(
        select(col(EntityTabularContribution.entity_id))
        .where(col(EntityTabularContribution.project_id) == run.project_id)
        .where(col(EntityTabularContribution.tenant_id) == run.tenant_id)
        .where(owned_by_clause(EntityTabularContribution, run.project_branch_id))
        .where(col(EntityTabularContribution.datatable_id) == datatable_id)
        .where(col(EntityTabularContribution.mapping_id) == mapping_id)
        .where(col(EntityTabularContribution.row_key) == _row_key(datatable_id, identity))
        .where(col(EntityTabularContribution.review_status) == "accepted")
        .limit(1)
    ).first()


def _finish(
    session: Session,
    run: OntologyOperationRun,
    status: str,
    error: str | None,
) -> None:
    from backend.models.base import utcnow

    run.status = status
    run.error = error
    run.executed_at = utcnow()
    session.add(run)


def record_observation_identity_correction_terminal_progress(
    session: Session,
    *,
    run: OntologyOperationRun,
) -> None:
    """Persist final progress in the operation's terminal transaction."""
    from backend.modules.ontology.operations.progress import record_operation_progress

    failed = run.status == "failed"
    cancelled = run.status == "cancelled"
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_KIND,
        status=(
            OPERATION_PROGRESS_FAILED
            if failed
            else OPERATION_PROGRESS_CANCELLED
            if cancelled
            else OPERATION_PROGRESS_COMPLETED
        ),
        stage="failed" if failed else "cancelled" if cancelled else "done",
        detail=(
            run.error or "Correction failed"
            if failed
            else "Correction cancelled before commit"
            if cancelled
            else ""
        ),
    )


def _engine(session: Session) -> Engine:
    bind = session.get_bind()
    return bind.engine if isinstance(bind, Connection) else bind


@contextmanager
def _progress_session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as side:
        yield side


__all__ = [
    "OPERATION_KIND",
    "ObservationIdentityCorrectionCancelled",
    "enqueue_observation_identity_correction",
    "execute_observation_identity_correction",
    "record_observation_identity_correction_terminal_progress",
]
