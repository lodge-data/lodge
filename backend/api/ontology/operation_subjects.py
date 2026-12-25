"""Record-access boundaries shared by operation-run routes.

An operation run is about its target entity. A caller may see or act on a run
only when they may read that entity (row-level security on the request
session) and, for a non-read operation, when that operation is admitted for it.
Refusal is the same 404 a missing record gets.
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.endpoint_disclosure import unreadable_endpoint_runs
from backend.modules.ontology.operations.model_result_access import unreadable_model_results
from backend.modules.ontology.operations.run_scope import in_recorded_scope
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.data_access.rules import AccessOperation


def _enforce_subject(
    session: Session,
    *,
    project_id: uuid.UUID,
    kind: AssetKind,
    record_id: uuid.UUID,
    operation: AccessOperation,
    detail: str,
) -> None:
    # A write's own admission below also requires every read requirement, so
    # the visibility probe only needs the operation for non-write disclosures.
    probe: AccessOperation = "read" if operation == "write" else operation
    if hidden_ids(session, project_id, kind, [record_id], probe):
        raise HTTPException(status_code=404, detail=detail)
    if operation != "write":
        return
    try:
        require_operation(session, project_id, kind, record_id, "write")
    except OperationRefused as exc:
        raise HTTPException(status_code=404, detail=detail) from exc


def enforce_operation_entity_subject(
    session: Session,
    *,
    entity: Entity,
    operation: AccessOperation,
    detail: str,
) -> None:
    _enforce_subject(
        session,
        project_id=entity.project_id,
        kind=AssetKind.ENTITY,
        record_id=entity.id,
        operation=operation,
        detail=detail,
    )


def enforce_operation_run_subject(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation: AccessOperation,
) -> None:
    def check() -> None:
        _enforce_subject(
            session,
            project_id=run.project_id,
            kind=AssetKind.ENTITY,
            record_id=run.target_entity_id,
            operation=operation,
            detail="operation run not found",
        )
        _enforce_subject(
            session,
            project_id=run.project_id,
            kind=AssetKind.ONTOLOGY_OPERATION,
            record_id=run.id,
            operation=operation,
            detail="operation run not found",
        )
        if unreadable_endpoint_runs(session, [run]) or (
            operation == "read" and unreadable_model_results(session, [run])
        ):
            raise HTTPException(status_code=404, detail="operation run not found")

    # Native operators deliberately review a run from another checkout. Its
    # own branch supplies record policy; publication aliases first require
    # Main ownership and a Main-visible target before reaching this handler.
    in_recorded_scope(run, check, session=session)


__all__ = ["enforce_operation_entity_subject", "enforce_operation_run_subject"]
