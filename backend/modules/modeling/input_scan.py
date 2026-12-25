"""Derive one model input binding's row requirements from its stored rows."""

from __future__ import annotations

import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.core.tables.access.historical_identity import (
    OriginalInputChanged,
    OriginalInputIdentityUnavailable,
    _match_current_input_rows,
    create_input_identities,
    record_input_rows,
)
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.access.selected_stream import _sources
from backend.core.tables.access.source_rows import attest_legacy_source_rows
from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.input_evidence import InputEvidence


def scan_input_binding(
    session: Session,
    *,
    table,
    transaction_id: uuid.UUID,
    current,
    names: Sequence[str],
    governor,
    source_head: dict[str, Any],
    current_head: dict[str, Any] | None,
    migration_review: bool,
    checkpoint: Callable[[], None],
) -> InputEvidence:
    """Read the original snapshot and, when ``current_head`` is given, match its rows.

    The result depends only on stored rows and the two heads, never on who
    reads; the caller checks every requirement against the reader's scope.
    Without ``current_head`` only the original requirements are derived.
    """
    original_reads: set[str] = set()
    original_exports: set[str] = set()
    physical = replace(
        governor,
        hidden_columns=frozenset(),
        retain_tuple=True,
        require_all_rows=False,
        physical_verification="groups",
    )
    with tempfile.TemporaryDirectory(prefix="lodge-model-input-") as scratch:
        with sqlite3.connect(str(Path(scratch) / "rows.sqlite")) as identities:
            create_input_identities(identities)
            with open_datatable_arrow_stream(
                session, table, transaction_id=transaction_id, governor=physical
            ) as stream:
                for batch in stream.iter_physical_batches(columns=None, max_batch_rows=1024):
                    checkpoint()
                    rows = batch.to_pylist()
                    unsigned_history = (
                        ROW_PROVENANCE_COLUMN not in batch.column_names
                        and table.live_transaction_id != transaction_id
                    )
                    if unsigned_history and not migration_review:
                        raise ModelAdmissionError(
                            "model_input_evidence_missing",
                            "The historical input has no authenticated row evidence. "
                            "Create a fresh table snapshot and rerun.",
                            status_code=409,
                        )
                    if ROW_PROVENANCE_COLUMN not in batch.column_names and not unsigned_history:
                        rows = attest_legacy_source_rows(
                            session,
                            table,
                            rows,
                            head=source_head,
                            physical_columns=batch.column_names,
                            selected_columns=list(names),
                            operation="read",
                        )
                    # Migration-reviewed history supplies identities from its
                    # retained snapshot, never invented row authentication.
                    # Every identity must match a currently authenticated
                    # source row below; missing or denied rows fail closed.
                    evidence = (
                        []
                        if unsigned_history
                        else _sources(
                            session,
                            table,
                            uuid.UUID(source_head["logical_id"]),
                            rows,
                            source_head["transaction"],
                        )
                    )
                    record_input_rows(identities, rows, names)
                    for operations in evidence:
                        original_reads.update(operations.get("read", {}).values())
                        original_exports.update(operations.get("export", {}).values())
            matched = False
            matched_reads: set[str] = set()
            matched_exports: set[str] = set()
            if current_head is not None:
                # Live table floors are the caller's; only row requirements are derived here.
                rows_only = {**current_head, "operation_floors": {"read": [], "export": []}}
                try:
                    matched_reads, matched_exports = _match_current_input_rows(
                        session, current, identities, names, checkpoint, rows_only
                    )
                    matched = True
                except OriginalInputIdentityUnavailable:
                    pass
                except OriginalInputChanged as exc:
                    raise ModelAdmissionError(
                        "model_input_changed", str(exc), status_code=409
                    ) from None
    return InputEvidence(
        matched=matched,
        original_reads=frozenset(original_reads),
        original_exports=frozenset(original_exports),
        matched_reads=frozenset(matched_reads),
        matched_exports=frozenset(matched_exports),
    )


__all__ = ["scan_input_binding"]
