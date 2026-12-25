"""Iceberg read path: stream a snapshot into DuckDB / Arrow.

The scale fix. A native DataTable read pulls the whole Parquet blob into a
Python Arrow table before DuckDB ever sees it (the ~500K-row ceiling). For an
Iceberg table we instead hand DuckDB a PyIceberg ``to_arrow_batch_reader()``
and let DuckDB pull batches into a TEMP TABLE: Python holds one batch at a time
and DuckDB spills to disk if the table is large, so memory is bounded by the
working set rather than the table size.

Crucially, PyIceberg reads the data files through its OWN FileIO (pyarrow
S3/local) — DuckDB never touches a file path — so the connection keeps its
``enable_external_access = false`` lockdown unchanged. No new file-access
surface is opened. The TEMP TABLE is re-readable, so multi-reference queries
(self-joins, CTE re-use) are correct, unlike a one-shot registered reader.

Time-travel pins the scan to the Lodge transaction's ``iceberg_snapshot_id``.
``limit`` pushes a row cap into the scan so a preview of a 100M-row table only
materialises the rows it needs.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Optional

from backend.core.security.sql_safety import quote_ident

if TYPE_CHECKING:
    import duckdb
    import pyarrow as pa
    from pyiceberg.table import DataScan

    from backend.core.tables.access.governor import ReadGovernor

logger = logging.getLogger(__name__)


def _scan(
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    snapshot_id: Optional[int],
    limit: Optional[int],
    *,
    governor: "ReadGovernor",
    complete_reader: bool = False,
) -> "DataScan":
    """Build a PyIceberg ``DataScan`` for the table, pinned to ``snapshot_id``
    (time-travel) with an optional row ``limit`` pushed into the scan.

    The scan carries the reader's row predicate and column projection, so the
    ``limit`` counts rows the reader may see."""
    from backend.core.tables.access.iceberg import governed_scan_options
    from backend.core.tables.iceberg import get_catalog, table_identifier

    catalog = get_catalog()
    table = catalog.load_table(table_identifier(project_id, datatable_id, tenant_id=tenant_id))
    scan_kwargs: dict = governed_scan_options(table, governor)
    if governor.physical_verification is not None:
        if not complete_reader:
            from backend.core.tables.access.governor import CompleteCopyRefused

            raise CompleteCopyRefused("physical snapshots require row verification")
        scan_kwargs.pop("selected_fields", None)
    if governor.require_all_rows or governor.physical_verification == "groups":
        from backend.core.tables.access.governor import CompleteCopyRefused

        if not complete_reader:
            raise CompleteCopyRefused("physical snapshots require row verification")
        scan_kwargs.pop("row_filter", None)
    if snapshot_id is not None:
        scan_kwargs["snapshot_id"] = snapshot_id
    if limit is not None:
        scan_kwargs["limit"] = limit
    return table.scan(**scan_kwargs)


def _checked_reader(reader: Any, governor: "ReadGovernor") -> Any:
    if not governor.require_all_rows:
        return reader
    import pyarrow as pa

    def batches():
        for batch in reader:
            yield from governor.apply(pa.Table.from_batches([batch])).to_batches()

    return pa.RecordBatchReader.from_batches(reader.schema, batches())


def register_iceberg_datatable(
    con: "duckdb.DuckDBPyConnection",
    *,
    alias: str,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    snapshot_id: Optional[int],
    limit: Optional[int] = None,
    governor: "ReadGovernor",
) -> None:
    """Materialise the DataTable's Iceberg snapshot into a DuckDB TEMP TABLE
    named ``alias`` (the table's ``pg_table_name``, or ``dt`` for single-table
    reads). Must be called before the ``enable_external_access`` lockdown, like
    the native ``con.register`` path — the batch reader is consumed here, while
    file access (via PyIceberg's FileIO, not DuckDB) is still permitted."""
    reader = _scan(
        project_id,
        datatable_id,
        tenant_id,
        snapshot_id,
        limit,
        governor=governor,
        complete_reader=True,
    ).to_arrow_batch_reader()
    reader = _checked_reader(reader, governor)
    # ``alias`` is a validated pg_table_name (or the literal "dt"); the source
    # view name derives from it. quote_ident defends the interpolation.
    source_view = f"__ice_src_{alias}"
    con.register(source_view, reader)
    try:
        con.execute(
            f"CREATE TEMP TABLE {quote_ident(alias)} AS SELECT * FROM {quote_ident(source_view)}"
        )
    finally:
        # The reader is exhausted by the CTAS; drop the one-shot view so the
        # temp table is the only relation under ``alias``'s namespace.
        con.unregister(source_view)


def read_iceberg_arrow(
    *,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    snapshot_id: Optional[int],
    row_cap: Optional[int] = None,
    governor: "ReadGovernor",
) -> "pa.Table":
    """Read a DataTable's Iceberg snapshot into a single Arrow Table (the
    Arrow sibling of ``register_iceberg_datatable`` for callers outside DuckDB,
    for example, transform inputs). ``row_cap`` pushes a
    row limit into the scan so capped callers don't materialise the whole
    table."""
    result = _scan(
        project_id,
        datatable_id,
        tenant_id,
        snapshot_id,
        row_cap,
        governor=governor,
        complete_reader=True,
    ).to_arrow()
    return governor.apply(result) if governor.require_all_rows else result


def iceberg_scan(
    *,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    snapshot_id: Optional[int],
    governor: "ReadGovernor",
) -> "DataScan":
    """The snapshot-pinned scan itself, for callers that plan before reading."""
    return _scan(project_id, datatable_id, tenant_id, snapshot_id, None, governor=governor)


def iceberg_arrow_batch_reader(
    *,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    snapshot_id: Optional[int],
    row_cap: Optional[int] = None,
    columns: Sequence[str] | None = None,
    governor: "ReadGovernor",
) -> Any:
    """Return a fresh, snapshot-pinned reader for one bounded pass."""
    scan = _scan(
        project_id,
        datatable_id,
        tenant_id,
        snapshot_id,
        row_cap,
        governor=governor,
        complete_reader=True,
    )
    if columns:
        scan = scan.select(*governor.visible_columns(columns))
    return _checked_reader(scan.to_arrow_batch_reader(), governor)
