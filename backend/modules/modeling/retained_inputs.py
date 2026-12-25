"""Resolve receipt-bound original inputs against their canonical current table."""

import uuid

from sqlmodel import Session, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.tables.access.destination_rows import selection_head
from backend.models.modeling.lifecycle import ModelRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.read_fence import fenced, table_head_key
from backend.modules.modeling.run_inputs import resolve_transaction


def retained_transaction(session: Session, run: ModelRun, binding: dict):
    """Called only after the original run receipt and its complete sources pass.

    Native merge moves the transaction to Main. Iceberg retains the original
    branch snapshot. Neither changes the input bytes the run actually used.
    Current restrictions must follow Main in both cases.
    """
    if not is_main_owned(run, session):
        table, branch_transaction = resolve_transaction(
            session,
            project_id=run.project_id,
            project_branch_id=run.project_branch_id,
            table_id=uuid.UUID(binding["table_id"]),
            transaction_id=uuid.UUID(binding["transaction_id"]),
            allow_inherited=True,
        )
        return table, branch_transaction, table
    original = session.exec(
        select(DataTable)
        .where(
            DataTable.id == uuid.UUID(binding["table_id"]),
            DataTable.project_id == run.project_id,
            DataTable.tenant_id == run.tenant_id,
        )
        .execution_options(include_all_project_branches=True)
    ).one_or_none()
    transaction = session.exec(
        select(DataTableTransaction)
        .where(
            DataTableTransaction.id == uuid.UUID(binding["transaction_id"]),
            DataTableTransaction.tenant_id == run.tenant_id,
        )
        .execution_options(include_all_project_branches=True)
    ).one_or_none()
    if original is None or transaction is None:
        raise ModelAdmissionError(
            "input_not_found", "Original model input unavailable", status_code=404
        )
    if (
        is_main_owned(original, session)
        and is_main_owned(transaction, session)
        and transaction.datatable_id == original.id
    ):
        return original, transaction, original
    admitted = fenced(
        session,
        table_head_key(original),
        lambda: selection_head(session, original, (), operation="read"),
    )
    current = visible_scoped_row_or_none(session, DataTable, uuid.UUID(admitted["logical_id"]))
    if (
        current is None
        or current.project_id != run.project_id
        or current.tenant_id != run.tenant_id
        or not is_main_owned(current, session)
        or transaction.datatable_id not in {original.id, current.id}
    ):
        raise ModelAdmissionError(
            "input_not_found", "Original model input unavailable", status_code=404
        )
    physical = current if transaction.datatable_id == current.id else original
    return physical, transaction, current
