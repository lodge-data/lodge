"""Body logic for the bulk approve/cancel operation-run review endpoint."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.api.ontology.operations_context import _run_reads_with_context
from backend.api.ontology.operations_schemas import (
    OperationRunBulkReviewRead,
    OperationRunBulkReviewRequest,
    OperationRunBulkReviewResult,
    OperationRunRead,
)
from backend.core.connectors.security.requirements import ConnectionRequired
from backend.core.db.lock_contention import is_lock_contention
from backend.core.public_errors import BUSY
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations import (
    OperationPolicyError,
    OperationValidationError,
    approve_operation_run,
    cancel_operation_run,
    execute_operation_run,
)
from backend.modules.ontology.operations.approver_policy import RunApprover
from backend.modules.ontology.operations.run_scope import (
    load_operation_run,
    load_operation_runs,
    persist_recorded_failure,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids


def _bulk_review_runs(
    session: Session,
    *,
    body: OperationRunBulkReviewRequest,
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str],
    project: Project,
    approver: RunApprover,
    by_person: bool,
) -> OperationRunBulkReviewRead:
    seen: set[uuid.UUID] = set()
    run_ids: list[uuid.UUID] = []
    for run_id in body.run_ids:
        if run_id in seen:
            continue
        seen.add(run_id)
        run_ids.append(run_id)
    results: list[OperationRunBulkReviewResult] = []
    # One query for the whole decision. run_ids is capped at 500, so a
    # per-id lookup would be 500 round trips on a synchronous handler.
    runs_by_id = load_operation_runs(session, run_ids)
    # One admission for every target: a run about a record the caller cannot
    # read, or may not write, is reported exactly like a missing run.
    denied_target_ids = hidden_ids(
        session,
        project.id,
        AssetKind.ENTITY,
        [run.target_entity_id for run in runs_by_id.values()],
        "write",
    )
    if body.action == "cancel":
        for run_id in run_ids:
            run = runs_by_id.get(run_id)
            if (
                run is None
                or run.project_id != body.project_id
                or run.tenant_id != project.tenant_id
                or run.target_entity_id in denied_target_ids
            ):
                results.append(
                    OperationRunBulkReviewResult(
                        run_id=run_id,
                        ok=False,
                        error="operation run not found",
                    )
                )
                continue
            try:
                updated = cancel_operation_run(
                    session,
                    run=run,
                    actor_id=actor_id,
                    caller_capabilities=caller_capabilities,
                    approver=approver,
                )
                read = _run_reads_with_context(
                    session,
                    [updated],
                    caller_capabilities=caller_capabilities,
                )[0]
                results.append(
                    OperationRunBulkReviewResult(
                        run_id=run_id,
                        ok=True,
                        status=updated.status,
                        run=read,
                    )
                )
            except (OperationValidationError, OperationPolicyError) as exc:
                results.append(
                    OperationRunBulkReviewResult(
                        run_id=run_id,
                        ok=False,
                        status=getattr(run, "status", None),
                        error=str(exc),
                    )
                )
        session.flush()
        session.commit()
        succeeded = sum(1 for result in results if result.ok)
        return OperationRunBulkReviewRead(
            action=body.action,
            total=len(run_ids),
            succeeded=succeeded,
            failed=len(results) - succeeded,
            results=results,
        )
    for run_id in run_ids:
        run = runs_by_id.get(run_id)
        if (
            run is None
            or run.project_id != body.project_id
            or run.tenant_id != project.tenant_id
            or run.target_entity_id in denied_target_ids
        ):
            results.append(
                OperationRunBulkReviewResult(
                    run_id=run_id,
                    ok=False,
                    error="operation run not found",
                )
            )
            continue
        try:
            if body.action == "approve_execute":
                updated = approve_operation_run(
                    session,
                    run=run,
                    actor_id=actor_id,
                    caller_capabilities=caller_capabilities,
                    approver=approver,
                    # Per run: a held output is approved only at the version
                    # the reviewer read, as on the single-run route.
                    expected_version=body.expected_versions.get(run_id),
                    by_person=by_person,
                )
                session.flush()
                # Approving an agent's held output applies it in the same call
                # and succeeds the run; only an approved proposal still runs.
                if updated.status == "approved":
                    updated = execute_operation_run(
                        session,
                        run=updated,
                        actor_id=actor_id,
                        caller_capabilities=caller_capabilities,
                        by_person=by_person,
                    )
            else:
                updated = cancel_operation_run(
                    session,
                    run=run,
                    actor_id=actor_id,
                    caller_capabilities=caller_capabilities,
                    approver=approver,
                )
            read = _run_reads_with_context(
                session,
                [updated],
                caller_capabilities=caller_capabilities,
            )[0]
            session.commit()
            results.append(
                OperationRunBulkReviewResult(
                    run_id=run_id,
                    ok=True,
                    status=updated.status,
                    run=read,
                )
            )
        except ConnectionRequired:
            session.rollback()
            results.append(
                OperationRunBulkReviewResult(
                    run_id=run_id,
                    ok=False,
                    status=getattr(run, "status", None),
                    error="Needs connection. Open this action to sign in before approving it.",
                )
            )
        except (OperationValidationError, OperationPolicyError) as exc:
            # A validation error raised by an effect arrives with the run
            # already marked failed; keep that record. A guard's refusal
            # recorded nothing and rolls back.
            persist_recorded_failure(session, run)
            results.append(
                OperationRunBulkReviewResult(
                    run_id=run_id,
                    ok=False,
                    status=getattr(run, "status", None),
                    error=str(exc),
                )
            )
        except Exception as exc:
            error = BUSY if is_lock_contention(exc) else str(exc)
            # ``execute_operation_run`` records adapter/effect failures on
            # the run before re-raising. Preserve that per-run failure so a
            # later row in the bulk decision can still proceed.
            try:
                session.commit()
                failed_run = load_operation_run(session, run_id)
                failed_read: OperationRunRead | None = (
                    _run_reads_with_context(
                        session,
                        [failed_run],
                        caller_capabilities=caller_capabilities,
                    )[0]
                    if failed_run is not None
                    else None
                )
                results.append(
                    OperationRunBulkReviewResult(
                        run_id=run_id,
                        ok=False,
                        status=failed_run.status if failed_run is not None else None,
                        error=error,
                        run=failed_read,
                    )
                )
            except Exception:
                # persist_recorded_failure keeps a failure this call recorded;
                # anything else rolls back cleanly.
                persist_recorded_failure(session, run)
                results.append(
                    OperationRunBulkReviewResult(
                        run_id=run_id,
                        ok=False,
                        error=error,
                    )
                )
    succeeded = sum(1 for result in results if result.ok)
    return OperationRunBulkReviewRead(
        action=body.action,
        total=len(run_ids),
        succeeded=succeeded,
        failed=len(results) - succeeded,
        results=results,
    )
