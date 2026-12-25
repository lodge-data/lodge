"""Retain model input requirements before a prediction snapshot is published."""

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope


def protect_model_table_snapshot(
    session: Session, table, transaction, context: dict | None
) -> None:
    if not context or context.get("producer_kind") != "model_run":
        return
    from backend.models.modeling.lifecycle import ModelRun
    from backend.modules.modeling.finalization import ModelResultError
    from backend.modules.modeling.run_lineage import record_prediction_lineage
    from backend.modules.modeling.snapshot_access import protect_output, require_run

    try:
        run = session.get(ModelRun, uuid.UUID(str(context.get("producer_id"))))
        if (
            run is None
            or run.project_id != table.project_id
            or run.tenant_id != table.tenant_id
            or run.project_branch_id != table.project_branch_id
            or str(run.model_id) != context.get("model_id")
            or str(run.source_model_version_id) != context.get("model_version_id")
        ):
            raise ModelResultError("The prediction producer does not match its output table")
        # Verify the immutable person/input binding before restoring the writer
        # for ordinary canonical lineage. The publication command rechecks it.
        require_run(session, run)
        with (
            tenant_scope(run.tenant_id),
            principal_scope(AccessPrincipal("user", str(run.requested_by))),
        ):
            record_prediction_lineage(
                session,
                run,
                output_datatable_id=table.id,
                output_transaction_id=transaction.id,
            )
        protect_output(session, run, table, transaction_id=transaction.id)
    except HTTPException as exc:
        detail = exc.detail
        message = (
            detail.get("message", "Model inputs are unavailable")
            if isinstance(detail, dict)
            else detail
        )
        raise ModelResultError(str(message)) from None
