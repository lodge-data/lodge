"""Read an exact selected table snapshot and retain its current row restrictions."""

from __future__ import annotations

import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from backend.core.tables.access.destination_rows import selection_head
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.access.historical_identity import (
    create_input_identities,
    current_input_row_overlap,
    record_input_rows,
)
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.access.schema_markings import canonical_schema_markings
from backend.core.tables.access.selected_stream import (
    SelectedTableBatch,
    TableSelection,
    _sources,
    open_governed_table_selection,
)
from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.tables.transactions import DataTableTransaction


@contextmanager
def open_pinned_selection(
    session, table, user, *, transaction_id, columns, operation="read", checkpoint=lambda: None
):
    transaction = session.get(DataTableTransaction, transaction_id) if transaction_id else None
    if transaction_id and (
        transaction is None
        or transaction.datatable_id != table.id
        or transaction.project_branch_id != table.project_branch_id
    ):
        raise PermissionError("The selected table snapshot is unavailable")
    schema = transaction.schema_snapshot if transaction is not None else table.columns
    available = [str(c["name"]) for c in schema if not is_internal_column(str(c["name"]))]
    names = available if columns is None else list(columns)
    if not set(names) <= set(available):
        raise PermissionError("Selected snapshot columns are unavailable")
    markings = canonical_schema_markings(session, [(table, schema)])[0]
    required = set()
    for name in names:
        keys = markings.get(name, frozenset())
        if keys is None:
            raise CompleteCopyRefused("The historical column classification is unresolved")
        required.update(keys)
    from backend.core.agent.pipeline_read_evidence import record_table_reference

    record_table_reference(session, table, transaction_id, names, required)
    if transaction_id == table.live_transaction_id:
        with open_governed_table_selection(
            session, table, user, columns=names, operation=operation, complete_rows=True
        ) as selected:
            yield selected
        return
    # Reuse the ordinary content/policy/branch admission even when selecting history.
    with open_governed_table_selection(
        session, table, user, columns=names, operation=operation, limit=0
    ):
        pass
    governor = ReadGovernor.for_snapshot(session, table, transaction_id)
    if governor.visible_columns(names) != names:
        raise CompleteCopyRefused("The selected historical columns are unavailable")
    if not required <= governor.scope.cleared_markings:
        raise CompleteCopyRefused("The selected historical columns are unavailable")
    head = selection_head(session, table, names, operation=operation)
    physical = replace(
        governor,
        hidden_columns=frozenset(),
        retain_tuple=True,
        require_all_rows=False,
        physical_verification="groups",
    )
    with tempfile.TemporaryDirectory(prefix="lodge-pinned-input-") as scratch:
        with sqlite3.connect(str(Path(scratch) / "rows.sqlite")) as identities:
            create_input_identities(identities)
            with open_datatable_arrow_stream(
                session, table, transaction_id=transaction_id, governor=physical
            ) as stream:

                def batches():
                    for batch in stream.iter_physical_batches(
                        columns=stream.physical_schema.names, max_batch_rows=1024
                    ):
                        checkpoint()
                        if ROW_PROVENANCE_COLUMN not in batch.column_names:
                            raise PermissionError(
                                "Historical table row evidence is missing. "
                                "Restore a verified snapshot or select current data."
                            )
                        rows = batch.to_pylist()
                        evidence = _sources(
                            session, table, uuid.UUID(head["logical_id"]), rows, head["transaction"]
                        )
                        record_input_rows(identities, rows, names)
                        floors = {
                            op: set(values) for op, values in head["operation_floors"].items()
                        }
                        for operations in evidence:
                            for op, values in operations.items():
                                floors.setdefault(op, set()).update(values.values())
                        if any(
                            not governor.scope.sees_tuple(value)
                            for op in {"read", operation}
                            for value in floors.get(op, ())
                        ):
                            raise CompleteCopyRefused(
                                "The selected historical rows are unavailable"
                            )
                        selected = SelectedTableBatch(
                            batch.select(names),
                            batch,
                            frozenset(uuid.UUID(value) for value in floors["read"]),
                            {
                                op: frozenset(uuid.UUID(value) for value in values)
                                for op, values in floors.items()
                                if op != "read"
                            },
                            {
                                "columns": names,
                                "transaction_id": str(transaction_id),
                                "schema_markings": sorted(required),
                            },
                        )
                        from backend.core.agent.pipeline_read_evidence import record_table_batch

                        record_table_batch(session, table, selected)
                        yield selected
                    reads, exports = current_input_row_overlap(
                        session, table, identities, names, checkpoint
                    )
                    if any(
                        not governor.scope.sees_tuple(value)
                        for value in reads | (exports if operation == "export" else set())
                    ):
                        raise CompleteCopyRefused("The original input rows are no longer available")
                    from backend.core.agent.pipeline_read_evidence import current_evidence

                    state = current_evidence()
                    if state is not None:
                        state.add([], reads, exports)

                selection = TableSelection(batches(), stream.physical_schema)
                yield selection
                if not selection.completed:
                    raise PermissionError("The complete selected input must be read")
