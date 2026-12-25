"""Unattached execution metadata and lineage for the run's pinned source."""

from __future__ import annotations

from copy import deepcopy

from sqlalchemy import inspect
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.models.assets.materializations import AssetMaterialization
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.common import (
    STALE_SCHEMA_ERRORS,
    MappingValidationError,
    schema_fingerprint,
)


def materialization_source_snapshot(
    session: Session, *, datatable: DataTable, run: TabularOntologyMaterializationRun
) -> DataTable:
    """Copy scalar metadata into a transient value; never attach it to the session.

    A fresh constructor avoids sharing SQLAlchemy state with the live table.
    Historical schema comes from the transaction, not current table columns.
    """
    values = {
        attribute.key: deepcopy(getattr(datatable, attribute.key))
        for attribute in inspect(DataTable).column_attrs
    }
    if run.source_transaction_id != datatable.live_transaction_id:
        # Match the historical reader: branches may pin an inherited transaction
        # of the same table; the transaction's own branch need not be the checkout.
        transaction = session.get(DataTableTransaction, run.source_transaction_id)
        if (
            transaction is None
            or transaction.datatable_id != datatable.id
            or transaction.tenant_id != datatable.tenant_id
        ):
            raise MappingValidationError("Pinned materialization source transaction is unavailable")
        values["columns"] = deepcopy(transaction.schema_snapshot)
        values["row_count"] = (
            transaction.effective_row_count
            if transaction.effective_row_count is not None
            else transaction.row_count
        )
    values["live_transaction_id"] = run.source_transaction_id
    snapshot = DataTable(**values)
    if run.schema_fingerprint and not schema_matches_pin(snapshot, run.schema_fingerprint):
        raise MappingValidationError(STALE_SCHEMA_ERRORS[1])
    return snapshot


def schema_matches_pin(snapshot: DataTable, pinned: str) -> bool:
    """Whether ``snapshot`` is the schema the run was pinned to.

    The internal row-id column is bookkeeping, not schema: ingestion lists it
    in ``DataTable.columns`` on some batches and not on others (an upsert
    delta may omit it), so a mapping certified while it was listed pinned a
    fingerprint that the same table, one batch later, no longer produced.
    That alone could strand a mapping behind a table that kept refreshing,
    with every refresh failing this check. A pin is
    honoured when the schemas agree once that column is set aside.
    """

    if schema_fingerprint(snapshot) == pinned:
        return True
    columns = list(snapshot.columns or [])
    names = [column.get("name") for column in columns if isinstance(column, dict)]
    variants: list[list[dict]] = []
    if INTERNAL_ROW_ID_COLUMN in names:
        variants.append(
            [
                column
                for column in columns
                if not (isinstance(column, dict) and column.get("name") == INTERNAL_ROW_ID_COLUMN)
            ]
        )
    else:
        variants.append([*columns, {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"}])
    for variant in variants:
        candidate = _with_columns(snapshot, variant)
        if schema_fingerprint(candidate) == pinned:
            return True
    return False


def _with_columns(snapshot: DataTable, columns: list[dict]) -> DataTable:
    values = {
        attribute.key: deepcopy(getattr(snapshot, attribute.key))
        for attribute in inspect(DataTable).column_attrs
    }
    values["columns"] = columns
    return DataTable(**values)


def pinned_source_materialization(
    session: Session, *, datatable: DataTable, run: TabularOntologyMaterializationRun
) -> AssetMaterialization | None:
    """Bind lineage only to an event certifying the exact source transaction."""
    if run.source_transaction_id is None:
        return None
    return session.exec(
        select(AssetMaterialization)
        .where(
            AssetMaterialization.asset_kind == "datatable",
            AssetMaterialization.asset_id == datatable.id,
            AssetMaterialization.project_id == datatable.project_id,
            col(AssetMaterialization.tenant_id).is_not_distinct_from(datatable.tenant_id),
            branch_scope_clause(AssetMaterialization),
            col(AssetMaterialization.metadata_json)["transaction_id"].astext
            == str(run.source_transaction_id),
        )
        .order_by(col(AssetMaterialization.emitted_at).desc(), col(AssetMaterialization.id).desc())
        .limit(1)
    ).first()
