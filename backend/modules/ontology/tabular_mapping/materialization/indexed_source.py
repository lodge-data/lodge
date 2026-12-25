"""Reconstruct affected grouped identities from certified immutable file locators."""

from __future__ import annotations

from itertools import chain
from typing import Any

from sqlmodel import col, select

from backend.core.tables.duckdb.storage import _resolve_active_files
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.ancestry import transaction_ancestry as _ancestry
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
from backend.models.tables.identity_files import DataTableIdentityFileIndex as Coverage
from backend.models.tables.identity_files import DataTableIdentityFilePosition as Position
from backend.modules.ontology.tabular_mapping.common import _json_hash
from backend.modules.ontology.tabular_mapping.materialization.identity_file_index import (
    coverage_scope,
    identity_configuration,
)


def collect_indexed_source(
    session: Any,
    *,
    table: Any,
    transaction_id: Any,
    validation: Any,
    changes: Any,
    selected: Any,
    metrics: dict[str, float],
) -> bool:
    """Return false before selection when complete exact file coverage is absent."""
    if table.storage_format != STORAGE_FORMAT_NATIVE:
        metrics["identity_index_storage_fallback"] = 1
        return False
    schema = changes.arrow_schema
    config = identity_configuration(table.id, validation, schema)
    fingerprint = _json_hash(config)
    ancestry = set(_ancestry(session, table, transaction_id))
    files = _resolve_active_files(session, table, transaction_id)
    if any(
        file.begin_transaction_id not in ancestry or file.end_transaction_id in ancestry
        for file in files
    ):
        metrics["identity_index_visibility_fallback"] = 1
        return False
    data_files = [file for file in files if file.content == "data"]
    reader = changes._rows
    before_bytes, before_rows = reader.downloaded_bytes, reader.decoded_data_rows
    with datatable_storage_scope(table.tenant_id):
        for vector in files:
            if vector.content == "delete":
                reader.add_vector(
                    vector.parquet_object_key, pending=False, row_count=vector.row_count
                )
    live_files = []
    for file in data_files:
        selected.check()
        deleted, minimum, maximum = reader.db.execute(
            "SELECT count(*),min(pos),max(pos) FROM seen WHERE file=?", (str(file.id),)
        ).fetchone()
        if deleted and (minimum < 0 or maximum >= file.row_count):
            raise ValueError("identity index deletion position exceeds source file")
        if deleted != file.row_count:
            live_files.append(file)
        elif file.row_count:
            metrics["identity_index_fully_deleted_files"] = (
                metrics.get("identity_index_fully_deleted_files", 0) + 1
            )
    data_files = live_files
    metrics["identity_index_downloaded_bytes"] = reader.downloaded_bytes - before_bytes
    coverage = {
        row.file_id: row
        for row in session.exec(
            select(Coverage)
            .where(
                *coverage_scope(table, visible=True),
                col(Coverage.file_id).in_([file.id for file in data_files]),
                col(Coverage.identity_fingerprint) == fingerprint,
                col(Coverage.complete).is_(True),
            )
            .order_by(col(Coverage.project_branch_id).asc().nulls_first())
        )
    }
    missing_files = sum(
        file.id not in coverage
        or coverage[file.id].physical_rows != file.row_count
        or coverage[file.id].parquet_object_key != file.parquet_object_key
        for file in data_files
    )
    if missing_files:
        metrics["identity_index_missing_files"] = missing_files
        return False
    selected.db.execute(
        "CREATE TABLE indexed_positions(file TEXT, pos INTEGER, "
        "PRIMARY KEY(file,pos)) WITHOUT ROWID"
    )
    try:
        with datatable_storage_scope(table.tenant_id):
            selected.db.execute(
                "ATTACH DATABASE ? AS indexed_deletes", (str(reader.root / "changes.sqlite"),)
            )
            file_by_coverage = {header.id: str(file_id) for file_id, header in coverage.items()}
            coverage_ids = list(file_by_coverage)
            for keys in selected.key_batches():
                for start in range(0, len(coverage_ids), 500):
                    selected.check()
                    with session.execute(
                        select(Position.coverage_id, Position.position).where(
                            col(Position.coverage_id).in_(coverage_ids[start : start + 500]),
                            col(Position.row_key).in_(keys),
                        )
                    ).yield_per(2000) as cursor:
                        for page in cursor.partitions(2000):
                            selected.check()
                            selected.db.executemany(
                                "INSERT OR IGNORE INTO indexed_positions VALUES (?,?)",
                                [(file_by_coverage[row[0]], row[1]) for row in page],
                            )
                            selected.db.commit()
                            selected._check_capacity()
            for file in data_files:
                selected.check()
                positions = (
                    row[0]
                    for row in selected.db.execute(
                        "SELECT pos FROM indexed_positions candidate "
                        "WHERE candidate.file=? AND NOT EXISTS "
                        "(SELECT 1 FROM indexed_deletes.seen deleted "
                        "WHERE deleted.file=? AND deleted.pos=candidate.pos) "
                        "ORDER BY pos",
                        (str(file.id), str(file.id)),
                    )
                )
                first = next(positions, None)
                if first is None:
                    continue
                for batch, physical_positions in reader.read_positions(
                    file.parquet_object_key, chain((first,), positions)
                ):
                    selected.check()
                    rows = batch.to_pylist()
                    mask = [validation.row_matches(row) for row in rows]
                    import pyarrow as pa

                    selected.append(batch.filter(pa.array(mask, type=pa.bool_())))
                    metrics["identity_index_live_positions"] = metrics.get(
                        "identity_index_live_positions", 0
                    ) + len(physical_positions)
    finally:
        metrics["identity_index_downloaded_bytes"] = reader.downloaded_bytes - before_bytes
        metrics["identity_index_decoded_rows"] = reader.decoded_data_rows - before_rows
        metrics["identity_index_selected_rows"] = selected.count
    return True
