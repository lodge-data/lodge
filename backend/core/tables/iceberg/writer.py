"""Iceberg write operations for the DataTable storage engine.

Thin wrappers over PyIceberg's ``Table.overwrite``/``append``/``upsert`` that
(a) ensure the table exists with the right schema, (b) make each op idempotent
on the idempotency key, and (c) report the resulting snapshot id + total row
count so the caller can record a Lodge ledger row and update stats.

Idempotency: every op stamps its snapshot with the ``lodge.idempotency_key``
property and, before writing, skips the op if a snapshot already carries that
key. This closes the only unsafe window in the Lodge<->Iceberg consistency
model — the Iceberg commit lands first, so if the subsequent Postgres ledger
write rolls back, a retry with the same key would otherwise *re-apply* the op
(double-append). The Postgres ledger dedup (``_find_existing_transaction``)
handles the common retry; this handles the partial-failure retry.

Full-replace (snapshot) evolves a changed schema before overwriting so old
snapshots remain readable. Append/upsert evolve additively: an incoming column
the table lacks is added, and earlier rows read it as null. A type change on an
existing column is a real error, not something to paper over.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, NamedTuple

import pyarrow as pa

if TYPE_CHECKING:
    from pyiceberg.catalog import Catalog
    from pyiceberg.io import FileIO
    from pyiceberg.table import Table
    from pyiceberg.table.snapshots import Snapshot

    from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)

# Snapshot summary property carrying the Lodge idempotency key.
LODGE_IDEMPOTENCY_PROP = "lodge.idempotency_key"
# Keep repeated small writes from accumulating one manifest per batch. These
# merge metadata only: data files and historical snapshots remain intact.
MANIFEST_PROPERTIES = {
    "commit.manifest-merge.enabled": "true",
    "commit.manifest.min-count-to-merge": "10",
}


class SnapshotInfo(NamedTuple):
    """What a write op produced: the Iceberg snapshot id and the table's total
    row count after the op (read from the snapshot summary, authoritative)."""

    snapshot_id: int
    total_records: int


def _normalize_type(arrow_type: pa.DataType) -> str:
    # Iceberg surfaces strings as large_string on read; treat the two as one so
    # a stable-schema table isn't seen as "changed" between write and reload.
    if pa.types.is_large_string(arrow_type):
        return "string"
    return str(arrow_type)


def _signature(schema: pa.Schema) -> tuple[tuple[str, str], ...]:
    return tuple((f.name, _normalize_type(f.type)) for f in schema)


def _table_arrow_schema(table: "Table") -> pa.Schema:
    from pyiceberg.io.pyarrow import schema_to_pyarrow

    return schema_to_pyarrow(table.schema())


def _create_table(
    catalog: "Catalog", identifier: tuple[str, str], arrow_schema: pa.Schema
) -> "Table":
    """Create the table, ensuring its namespace exists first (namespace creation
    belongs on the create path, not on every commit). Tolerates a create race by
    reloading the winner's table."""
    from pyiceberg.exceptions import TableAlreadyExistsError

    catalog.create_namespace_if_not_exists(identifier[0])
    try:
        return catalog.create_table(identifier, schema=arrow_schema, properties=MANIFEST_PROPERTIES)
    except TableAlreadyExistsError:
        return catalog.load_table(identifier)


def ensure_table(
    catalog: "Catalog", identifier: tuple[str, str], arrow_schema: pa.Schema
) -> "Table":
    """Load the table, creating it with ``arrow_schema`` if absent. Used by the
    append/upsert paths (and the first commit, which is always a snapshot)."""
    from pyiceberg.exceptions import NoSuchTableError

    try:
        table = catalog.load_table(identifier)
    except NoSuchTableError:
        return _create_table(catalog, identifier, arrow_schema)
    missing: dict[str, Any] = {
        key: value for key, value in MANIFEST_PROPERTIES.items() if key not in table.properties
    }
    if missing:
        with table.transaction() as transaction:
            transaction.set_properties(**missing)
    return table


def ensure_table_for_write(
    catalog: "Catalog", identifier: tuple[str, str], arrow_schema: pa.Schema
) -> "Table":
    """Load or create the table, adding any incoming column it does not have yet.

    For appends and upserts, where schema evolution is additive: a column the
    write omits stays, because earlier rows still carry it. A type change on an
    existing column is incompatible and raises rather than rewriting history.
    """
    table = ensure_table(catalog, identifier, arrow_schema)
    known = {field.name for field in table.schema().fields}
    if set(arrow_schema.names) - known:
        with table.update_schema() as update:
            update.union_by_name(arrow_schema)
        return catalog.load_table(identifier)
    return table


def ensure_table_for_overwrite(
    catalog: "Catalog", identifier: tuple[str, str], arrow_schema: pa.Schema
) -> "Table":
    """Evolve the live schema for a full replace without losing old snapshots."""
    table = ensure_table(catalog, identifier, arrow_schema)
    if _signature(_table_arrow_schema(table)) != _signature(arrow_schema):
        incoming_names = set(arrow_schema.names)
        with table.update_schema(allow_incompatible_changes=True) as update:
            update.union_by_name(arrow_schema)
            for field in table.schema().fields:
                if field.name not in incoming_names:
                    update.delete_column(field.name)
        return catalog.load_table(identifier)
    return table


def drop_datatable_table(dt: "DataTable", *, strict: bool = False, checkpoint=None) -> int:
    """Drop the Iceberg table backing ``dt``: its catalog row and every file
    under its location; returns how many files were deleted.

    PyIceberg's ``drop_table`` removes only the catalog row, and ``purge_table``
    misses files of commits a rolled-back transaction discarded, so the whole
    location goes, through the metered FileIO. Idempotent and non-raising, like
    ``purge_blob_keys``: a missing table or disabled engine is logged and
    ignored, an undeletable file is logged and skipped."""
    from pyiceberg.exceptions import NoSuchTableError

    from backend.core.tables.iceberg import (
        IcebergNotEnabledError,
        get_catalog,
        table_identifier,
    )

    identifier = table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id)
    if strict:
        # Use the catalog's configured IO directly: a prior interrupted purge may
        # already have removed the metadata file needed by load_table().
        from pyiceberg.io import load_file_io

        catalog = get_catalog()
        own = f"{catalog.properties['warehouse'].rstrip('/')}/{identifier[0]}/{identifier[1]}"
        io = load_file_io(properties=catalog.properties, location=own)
        deleted = _delete_location(io, own, datatable_id=dt.id, strict=True, checkpoint=checkpoint)
        try:
            catalog.drop_table(identifier)
        except NoSuchTableError:
            pass
        return deleted
    try:
        catalog = get_catalog()
        table = catalog.load_table(identifier)
        catalog.drop_table(identifier)
    except (IcebergNotEnabledError, NoSuchTableError) as exc:
        logger.warning(
            "Iceberg catalog table %s not dropped for DataTable %s: %s",
            identifier,
            dt.id,
            exc,
        )
        return 0
    # Delete only the table's own directory, never where its metadata points:
    # a location anywhere else, even inside the warehouse, may be another
    # table's files.
    own = f"{catalog.properties['warehouse'].rstrip('/')}/{identifier[0]}/{identifier[1]}"
    if table.location().rstrip("/") != own:
        logger.warning(
            "Iceberg table %s of DataTable %s points at %s; only %s is deleted",
            identifier,
            dt.id,
            table.location(),
            own,
        )
    deleted = _delete_location(
        table.io, own, datatable_id=dt.id, strict=strict, checkpoint=checkpoint
    )
    return deleted


def _delete_location(
    io: "FileIO",
    location: str,
    *,
    datatable_id: object,
    strict: bool = False,
    checkpoint=None,
) -> int:
    """Delete every file under ``location`` through ``io``; returns the count."""
    from pyarrow.fs import FileSelector, FileType
    from pyiceberg.io.pyarrow import PyArrowFileIO

    if not isinstance(io, PyArrowFileIO):  # pragma: no cover - pinned by fileio.PYARROW_FILE_IO
        raise TypeError(f"Iceberg table IO must be PyArrowFileIO, got {type(io).__name__}")
    scheme, netloc, root = io.parse_location(location, io.properties)
    filesystem = io.fs_by_scheme(scheme, netloc)
    files = [
        entry.path
        for entry in filesystem.get_file_info(
            FileSelector(root, recursive=True, allow_not_found=True)
        )
        if entry.type == FileType.File
    ]
    deleted = 0
    for path in files:
        if checkpoint is not None:
            checkpoint()
        try:
            # parse_location returns the netloc inside the path for every
            # object-store scheme, and an absolute path for file://.
            io.delete(f"{scheme}://{path}")
        except Exception:  # noqa: BLE001 - best-effort callers continue after failures
            if strict:
                raise
            logger.warning(
                "Iceberg warehouse file %s of DataTable %s not deleted",
                path,
                datatable_id,
                exc_info=True,
            )
            continue
        deleted += 1
    if scheme == "file" and files and deleted == len(files):
        # A local warehouse keeps the emptied directories; object stores have none.
        filesystem.delete_dir(root)
    return deleted


def _existing_snapshot_for_key(table: "Table", idempotency_key: str) -> "Snapshot | None":
    # An upsert can commit a delete followed by an append under the same key.
    # Relink the completed result, never its intermediate delete snapshot.
    for snapshot in reversed(table.snapshots()):
        summary = snapshot.summary
        if summary is not None and summary.get(LODGE_IDEMPOTENCY_PROP) == idempotency_key:
            return snapshot
    return None


def _info_from(snapshot: "Snapshot") -> SnapshotInfo:
    summary = snapshot.summary
    total = int(summary.get("total-records", 0)) if summary is not None else 0
    return SnapshotInfo(snapshot_id=snapshot.snapshot_id, total_records=total)


def _current_info(table: "Table") -> SnapshotInfo:
    snapshot = table.current_snapshot()
    if snapshot is None:  # pragma: no cover - an op always produces a snapshot
        return SnapshotInfo(snapshot_id=0, total_records=0)
    return _info_from(snapshot)


def iceberg_overwrite(table: "Table", arrow: pa.Table, *, idempotency_key: str) -> SnapshotInfo:
    """Replace all rows. Idempotent on ``idempotency_key``."""
    existing = _existing_snapshot_for_key(table, idempotency_key)
    if existing is not None:
        return _info_from(existing)
    table.overwrite(arrow, snapshot_properties={LODGE_IDEMPOTENCY_PROP: idempotency_key})
    return _current_info(table)


def iceberg_append(table: "Table", arrow: pa.Table, *, idempotency_key: str) -> SnapshotInfo:
    """Append rows. Idempotent on ``idempotency_key`` (guards double-append on a
    partial-failure retry)."""
    existing = _existing_snapshot_for_key(table, idempotency_key)
    if existing is not None:
        return _info_from(existing)
    table.append(arrow, snapshot_properties={LODGE_IDEMPOTENCY_PROP: idempotency_key})
    return _current_info(table)


def iceberg_upsert(
    table: "Table", arrow: pa.Table, *, join_cols: list[str], idempotency_key: str
) -> SnapshotInfo:
    """Merge rows on ``join_cols`` (equality deletes). Idempotent on
    ``idempotency_key``."""
    existing = _existing_snapshot_for_key(table, idempotency_key)
    if existing is not None:
        return _info_from(existing)
    properties = {LODGE_IDEMPOTENCY_PROP: idempotency_key}
    if _schema_evolved_since_last_snapshot(table):
        _replace_matched_rows(table, arrow, join_cols=join_cols, snapshot_properties=properties)
    else:
        table.upsert(arrow, join_cols=join_cols, snapshot_properties=properties)
    return _current_info(table)


def _schema_evolved_since_last_snapshot(table: "Table") -> bool:
    snapshot = table.current_snapshot()
    return (
        snapshot is not None
        and snapshot.schema_id is not None
        and snapshot.schema_id != table.metadata.current_schema_id
    )


def _replace_matched_rows(
    table: "Table",
    arrow: pa.Table,
    *,
    join_cols: list[str],
    snapshot_properties: dict[str, str],
) -> None:
    """Upsert as one transaction: delete the rows ``arrow`` matches, then append it.

    ``Table.upsert`` reads the matched rows through the branch's latest
    snapshot, which projects with the schema that snapshot was written under.
    Right after a column is added that schema lacks it, and the comparison of
    incoming against matched rows fails. Deleting by key and appending gives the
    same rows, and the new snapshot carries the evolved schema, so the next
    upsert takes the normal path.
    """
    from pyiceberg.table import upsert_util

    if upsert_util.has_duplicate_rows(arrow, join_cols):
        raise ValueError(
            "Duplicate rows found in source dataset based on the key columns. No upsert executed"
        )
    with table.transaction() as transaction:
        transaction.delete(
            upsert_util.create_match_filter(arrow, join_cols),
            snapshot_properties=snapshot_properties,
        )
        transaction.append(arrow, snapshot_properties=snapshot_properties)
