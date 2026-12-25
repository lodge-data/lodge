"""Operator-facing email preview, provenance, and input snapshot reads for operation runs."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.operation_subjects import enforce_operation_run_subject
from backend.api.ontology.operations_context import (
    _run_reads_with_context,
    graph_snapshot_readable,
)
from backend.api.ontology.operations_email_preview import build_email_preview
from backend.api.ontology.operations_schemas import OperationEventRead, OperationRunRead
from backend.core.auth.base import AuthUser
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_comparison import (
    MAX_COMPARISON_ALTERNATIVES,
    compare_external_task_outcomes,
)
from backend.modules.ontology.operations.input_snapshots import (
    SNAPSHOT_SHA_KEY,
    InputSnapshotIntegrityError,
    load_verified_input_snapshot,
)
from backend.modules.ontology.operations.provenance import build_operation_provenance_chain
from backend.modules.ontology.operations.run_queries import operation_events_for_run
from backend.modules.ontology.operations.run_scope import (
    in_recorded_scope,
    load_operation_run,
    load_operation_runs,
)
from backend.modules.ontology.operations.run_users import (
    run_people,
    user_label,
    users_in_scope,
)
from backend.modules.permissions.disclosure import is_public_disclosure

router = APIRouter()


@router.get("/operation-runs/comparison")
def operation_outcome_comparison(
    run_id: list[uuid.UUID] = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return selected external-task futures against one immutable world."""

    if not 2 <= len(run_id) <= MAX_COMPARISON_ALTERNATIVES or len(set(run_id)) != len(run_id):
        raise HTTPException(
            status_code=422,
            detail=(
                "comparison requires between 2 and "
                f"{MAX_COMPARISON_ALTERNATIVES} unique operation run IDs"
            ),
        )
    with get_session() as session:
        first = load_operation_run(session, run_id[0])
        if first is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        authz = verify_project_capability(session, first.project_id, user, "operation.run.read")
        runs_by_id = load_operation_runs(session, run_id, project_id=first.project_id)
        if len(runs_by_id) != len(run_id):
            raise HTTPException(status_code=404, detail="operation run not found")
        runs = [runs_by_id[value] for value in run_id]
        if any(run.tenant_id != first.tenant_id for run in runs):
            raise HTTPException(status_code=422, detail="comparison runs must share one tenant")
        if any(
            run.project_branch_id != first.project_branch_id
            or run.target_entity_id != first.target_entity_id
            for run in runs
        ):
            raise HTTPException(
                status_code=422,
                detail="comparison runs must share one branch and target entity",
            )
        for run in runs:
            enforce_operation_run_subject(
                session,
                run=run,
                operation="read",
            )

        def build() -> dict:
            reads = _run_reads_with_context(
                session,
                runs,
                caller_capabilities=authz.capabilities,
            )
            return compare_external_task_outcomes(reads)

        try:
            return in_recorded_scope(first, build, session=session)
        except OperationValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/operation-runs/{run_id}/email-preview",
    response_model=dict[str, Any],
    responses={204: {"description": "The run's operation does not send email."}},
)
def email_preview(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any] | Response:
    """Preview the complete email payload without invoking a delivery provider.

    204 when the run's operation does not send email: review surfaces ask for
    every pending run, and a run with no email is not an error."""
    with get_session() as session:
        run = load_operation_run(session, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        verify_project_capability(session, run.project_id, user, "operation.run.read")
        enforce_operation_run_subject(
            session,
            run=run,
            operation="read",
        )
        preview = build_email_preview(
            session,
            run=run,
            user=user,
            parse_actor=parse_actor,
        )
        if preview is None:
            return Response(status_code=204)
        return preview


@router.get("/operation-runs/{run_id}/provenance")
def operation_provenance(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return the ordered decision-provenance chain for a proposed operation."""
    with get_session() as session:
        run = load_operation_run(session, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        verify_project_capability(session, run.project_id, user, "operation.run.read")
        enforce_operation_run_subject(
            session,
            run=run,
            operation="read",
        )
        return in_recorded_scope(
            run,
            lambda: build_operation_provenance_chain(session, run=run),
            session=session,
        )


@router.get("/operation-runs/{run_id}/input-snapshot")
def operation_input_snapshot(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return the exact, digest-verified graph a function-backed operation evaluated."""
    with get_session() as session:
        run = load_operation_run(session, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        verify_project_capability(session, run.project_id, user, "operation.run.read")
        enforce_operation_run_subject(
            session,
            run=run,
            operation="read",
        )
        try:
            return in_recorded_scope(
                run,
                lambda: _input_snapshot_read(session, run=run),
                session=session,
            )
        except InputSnapshotIntegrityError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


def _input_snapshot_read(
    session: Session,
    *,
    run: OntologyOperationRun,
) -> dict[str, Any]:
    result = run.result if isinstance(run.result, dict) else {}
    if result.get(SNAPSHOT_SHA_KEY) is None:
        raise HTTPException(status_code=404, detail="operation run has no input snapshot")
    response: dict[str, Any] = dict.fromkeys(_SNAPSHOT_RESPONSE_KEYS)
    response.update(run_id=str(run.id), withheld=False)
    # The run read's own rule: the graph input is all or nothing, visible only
    # when the caller can read every entity, relationship, and property it
    # covers. Redacting properties of a frozen input would misrepresent what
    # the function evaluated.
    if not graph_snapshot_readable(session, run):
        response.update(
            withheld=True,
            reason=(
                "the input snapshot covers entities, relationships, or properties this "
                "caller cannot read, so neither the snapshot nor its digest is returned"
            ),
        )
        return response
    row, snapshot = load_verified_input_snapshot(session, run)
    response.update(
        sha256=row.sha256,
        byte_size=len(row.snapshot.encode()),
        schema_version=snapshot.get("schema_version"),
        entity_count=len(snapshot.get("entities") or []),
        relationship_count=len(snapshot.get("relationships") or []),
        created_at=row.created_at.isoformat(),
        snapshot=snapshot,
    )
    return response


_SNAPSHOT_RESPONSE_KEYS = (
    "run_id",
    "withheld",
    "reason",
    "sha256",
    "byte_size",
    "schema_version",
    "entity_count",
    "relationship_count",
    "created_at",
    "snapshot",
)


@router.get("/operation-runs/{run_id}", response_model=OperationRunRead)
def get_operation_run(
    run_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    """Resolve one readable run through its normal project and record gates."""
    with get_session() as session:
        run = load_operation_run(session, run_id, project_id=project_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        authz = verify_project_capability(session, run.project_id, user, "operation.run.read")
        enforce_operation_run_subject(session, run=run, operation="read")
        return in_recorded_scope(
            run,
            lambda: _run_reads_with_context(session, [run], caller_capabilities=authz.capabilities)[
                0
            ],
            session=session,
        )


@router.get("/operation-runs/{run_id}/events", response_model=list[OperationEventRead])
def get_operation_run_events(
    run_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> list[OperationEventRead]:
    with get_session() as session:
        run = load_operation_run(session, run_id, project_id=project_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        authz = verify_project_capability(session, run.project_id, user, "operation.run.read")
        enforce_operation_run_subject(session, run=run, operation="read")

        def build() -> list[OperationEventRead]:
            rows = operation_events_for_run(session, run_id=run.id, tenant_id=run.tenant_id)
            # The run's people and every event's actor, in one query scoped to
            # the run's tenant and project.
            people = run_people([run]) | {row.actor_user_id for row in rows if row.actor_user_id}
            users = users_in_scope(session, [run], people)
            read = _run_reads_with_context(
                session, [run], caller_capabilities=authz.capabilities, users_by_id=users
            )[0]
            # History may quote the same inputs, errors and results the current
            # run withholds. Preserve the complete stored audit, with explicit
            # withholding on this caller's projection rather than leaking it.
            withheld = (
                # Historical payloads can reference inputs no longer present
                # on the run. They have no immutable disclosure index, so
                # published apps release audit metadata, not those raw values.
                is_public_disclosure()
                or read.parameters_withheld
                or read.result_withheld
                or read.error != run.error
                or read.result != (run.result or {})
            )
            with_email = "operation.run.approve" in authz.capabilities
            result = []
            for row in rows:
                event = OperationEventRead.model_validate(row)
                event.actor_display_name = user_label(
                    users, row.actor_user_id, with_email=with_email
                )
                if withheld:
                    event.payload = {}
                    event.payload_withheld = True
                result.append(event)
            return result

        return in_recorded_scope(run, build, session=session)


__all__ = ["router"]
