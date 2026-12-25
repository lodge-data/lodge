"""Bounded logical timeline reads with position deletes and normal row filtering."""

import tempfile
import time
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import numpy as np
import pyarrow as pa

from backend.core.ontology.branch_visibility import is_owned_by, owner_of
from backend.core.tables.duckdb.arrow_schema import (
    _merge_declared_and_footer_schema,
    _schema_from_datatable,
)
from backend.core.tables.duckdb.delete_positions import _decode
from backend.core.tables.duckdb.merge import _batch_rows_for, _conform_to_schema, _filter_data_file
from backend.core.tables.duckdb.storage import _resolve_active_files
from backend.core.tables.storage.parquet import _get_backend
from backend.core.tables.storage.row_scan import filter_arrow_table
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.change_rows import ChangeRows
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG
from backend.modules.ontology.tabular_mapping.materialization.recovery_iceberg_source import (
    iter_iceberg_snapshot_batches,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    _snapshot_parquet,
)


def _manifest(files):
    return [(str(f.id), f.parquet_object_key, f.content, f.row_count, f.size_bytes) for f in files]


def _delete_batch(batch):
    """Reject malformed deletes before using the normal compact decoder."""
    if (
        batch.column_names != ["file_id", "pos"]
        or not pa.types.is_integer(batch.column("pos").type)
        or batch.column("pos").null_count
        or any(pos < 0 or pos > 2**63 - 1 for pos in batch.column("pos").to_pylist())
    ):
        raise ValueError("Timeline source has malformed position deletes")
    for value in batch.column("file_id").to_pylist():
        try:
            if not isinstance(value, UUID):
                UUID(value)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("Timeline source has malformed delete identities") from exc
    return _decode(batch)


def iter_timeline_source_batches(
    session,
    *,
    table,
    transaction_id,
    columns,
    row_predicates,
    check_cancel,
    audit,
    limits,
    local_file,
    max_local_bytes,
):
    """Read every logical row once; exhaustion is input evidence, not a baseline.

    The caller reserves the local-file capacity and consumes each yielded batch
    before requesting the next. Only one small Parquet object is retained at a
    time; larger objects use the existing bounded range reader. All delete rows
    are validated, including positions in fully deleted files that need no read.
    """
    audit.clear()
    audit.update(complete=False, files=[], decoded_rows=0, logical_rows=0, matching_rows=0)
    if (
        not callable(check_cancel)
        or not 0 < len(columns) <= 1024
        or len(set(columns)) != len(columns)
        or any(not isinstance(name, str) or not name for name in columns)
        or set(row_predicates) - set(columns)
        or not isinstance(local_file, Path)
        or local_file.exists()
        or local_file.is_symlink()
        or type(max_local_bytes) is not int
        or not 0 < max_local_bytes <= 64 * 1024**2
        or any(
            type(getattr(limits, key)) is not int
            for key in ("files", "seconds", "decoded_rows", "downloaded_bytes")
        )
        or not 0 < limits.files <= 1024
        or not 0 < limits.seconds <= 120
        or not 0 < limits.decoded_rows <= 4_000_000
        or not 0 < limits.downloaded_bytes <= 768 * 1024**2
    ):
        raise ValueError("Timeline source verification requires explicit bounded inputs")
    if table.storage_format == STORAGE_FORMAT_ICEBERG:
        yield from _iceberg_timeline_batches(
            session,
            table=table,
            transaction_id=transaction_id,
            columns=columns,
            row_predicates=row_predicates,
            check_cancel=check_cancel,
            audit=audit,
            limits=limits,
        )
        return
    started = time.monotonic()
    scope = (table.id, table.project_id, table.tenant_id, table.project_branch_id)
    declared_columns = deepcopy(table.columns)
    reader = None

    def check():
        check_cancel()
        if time.monotonic() - started > limits.seconds or (
            reader is not None
            and (
                reader.downloaded_bytes > limits.downloaded_bytes
                or reader.decoded_data_rows > limits.decoded_rows
            )
        ):
            raise ValueError("Timeline source verification reached its resource bound")

    def current_files():
        check()
        session.refresh(table)
        if scope != (table.id, table.project_id, table.tenant_id, table.project_branch_id) or (
            transaction_id is None
            or table.live_transaction_id != transaction_id
            or table.archived_at is not None
            or table.columns != declared_columns
        ):
            raise ValueError("Timeline source changed during verification")
        files = _resolve_active_files(session, table, transaction_id)
        owner = owner_of(table, session=session)
        for file in files:
            session.refresh(file)
            if (
                file.datatable_id != table.id
                or file.tenant_id != table.tenant_id
                or not is_owned_by(file, owner, session=session)
                or file.content not in {"data", "delete"}
                or type(file.row_count) is not int
                or file.row_count < 0
                or type(file.size_bytes) is not int
                or file.size_bytes < 0
            ):
                raise ValueError("Timeline source catalog is outside its supported scope")
        if (
            not 0 < len(files) <= limits.files
            or len({f.id for f in files}) != len(files)
            or sum(f.row_count for f in files) > limits.decoded_rows
            or sum(f.size_bytes for f in files) > limits.downloaded_bytes
        ):
            raise ValueError("Timeline source catalog exceeds its resource bound")
        return files

    files = current_files()
    expected = _manifest(files)
    data_files = {f.id: f for f in files if f.content == "data"}
    schema = _schema_from_datatable(table)
    effective_schema = None
    projected_schema = None
    chunks = {}
    with tempfile.TemporaryDirectory(prefix="timeline-source-") as temporary:
        reader = ChangeRows(
            Path(temporary), columns, 1024, check, 8 * 1024**2, allow_thread_handoff=True
        )
        try:
            with datatable_storage_scope(table.tenant_id):
                backend = _get_backend()

                def batches(file, requested):
                    nonlocal effective_schema, projected_schema
                    check()
                    size = backend.stored_size(file.parquet_object_key)
                    if type(size) is not int or size <= 0:
                        raise ValueError("Timeline source object has no physical size")
                    count = 0
                    with _snapshot_parquet(
                        reader, file.parquet_object_key, size, local_file, max_local_bytes, check
                    ) as parquet:
                        footer = parquet.schema_arrow
                        available = set(footer.names)
                        if file.content == "data" and effective_schema is None:
                            effective_schema = _merge_declared_and_footer_schema(schema, footer)
                            if not set(columns).issubset(effective_schema.names):
                                raise ValueError("Timeline source definition columns are missing")
                            projected_schema = pa.schema(
                                [effective_schema.field(name) for name in columns]
                            )
                        if parquet.metadata.num_rows != file.row_count:
                            raise ValueError("Timeline source physical row count changed")
                        selected = [name for name in requested if name in available]
                        for batch in parquet.iter_batches(
                            columns=selected,
                            batch_size=min(1024, _batch_rows_for(parquet, 8 * 1024**2)),
                        ):
                            reader.decoded_data_rows += batch.num_rows
                            count += batch.num_rows
                            check()
                            yield pa.Table.from_batches([batch]), footer
                    if count != file.row_count:
                        raise ValueError("Timeline source file was not completely consumed")
                    audit["files"].append(
                        {"id": str(file.id), "rows": count, "content": file.content}
                    )

                for file in files:
                    if file.content == "delete":
                        for batch, _ in batches(file, ["file_id", "pos"]):
                            for target, positions in _delete_batch(batch).items():
                                chunks.setdefault(target, []).append(positions)
                deletes = {key: np.unique(np.concatenate(values)) for key, values in chunks.items()}
                del chunks
                for key, positions in deletes.items():
                    if (
                        key in data_files
                        and len(positions)
                        and (positions[0] < 0 or positions[-1] >= data_files[key].row_count)
                    ):
                        raise ValueError("Timeline delete position is outside its source file")
                expected_logical = sum(
                    f.row_count - len(deletes.get(f.id, ())) for f in data_files.values()
                )
                for file in data_files.values():
                    if (
                        effective_schema is not None
                        and file.row_count
                        and len(deletes.get(file.id, ())) == file.row_count
                    ):
                        audit["files"].append(
                            {"id": str(file.id), "rows": 0, "fully_deleted": True}
                        )
                        continue
                    offset = 0
                    for batch, footer in batches(file, columns):
                        assert projected_schema is not None
                        conformed = _conform_to_schema(batch, projected_schema)
                        logical = _filter_data_file(
                            file, conformed, deletes, position_offset=offset
                        )
                        offset += batch.num_rows
                        audit["logical_rows"] += logical.num_rows
                        filtered = filter_arrow_table(logical, row_predicates)
                        audit["matching_rows"] += filtered.num_rows
                        check()
                        yield filtered
                if (
                    audit["logical_rows"] != expected_logical
                    or _manifest(current_files()) != expected
                ):
                    raise ValueError("Timeline source completeness or catalog changed")
        finally:
            audit.update(
                decoded_rows=reader.decoded_data_rows,
                downloaded_bytes=reader.downloaded_bytes,
                seconds=round(time.monotonic() - started, 3),
            )
            reader.close()
        audit["complete"] = True


def _iceberg_timeline_batches(
    session, *, table, transaction_id, columns, row_predicates, check_cancel, audit, limits
):
    """The Iceberg timeline read: the pinned snapshot holds logical rows only."""
    schema = _schema_from_datatable(table)
    projected_schema = None
    for batch in iter_iceberg_snapshot_batches(
        session,
        table=table,
        transaction_id=transaction_id,
        columns=columns,
        check_cancel=check_cancel,
        audit=audit,
        limits=limits,
        bound_error="Timeline source verification reached its resource bound",
    ):
        logical = pa.Table.from_batches([batch])
        if projected_schema is None:
            effective_schema = _merge_declared_and_footer_schema(schema, logical.schema)
            projected_schema = pa.schema([effective_schema.field(name) for name in columns])
        logical = _conform_to_schema(logical, projected_schema)
        audit["logical_rows"] += logical.num_rows
        filtered = filter_arrow_table(logical, row_predicates)
        audit["matching_rows"] += filtered.num_rows
        yield filtered
    audit["complete"] = True


def iter_timeline_evidence_batches(
    batches, *, table, definitions, identity_columns, spool, source_audit, check_cancel
):
    """Observe and yield each source batch; only full consumption seals evidence."""
    import json
    from contextlib import closing

    from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_values import (
        timeline_row_digests,
    )
    from backend.modules.ontology.timeseries.cache_source import _timestamp_micros, identity_cell
    from backend.modules.ontology.timeseries.sql import timestamp_normalizer

    definitions = sorted(definitions, key=lambda item: item.property_name)
    identity_columns = sorted(identity_columns)
    if (
        not 0 < len(definitions) <= 1024
        or len({item.property_name for item in definitions}) != len(definitions)
        or len({item.timestamp_column for item in definitions}) != 1
        or any(item.value_type not in {"number", "string", "boolean"} for item in definitions)
        or not identity_columns
        or len(set(identity_columns)) != len(identity_columns)
        or spool.rows
        or spool.sealed
    ):
        raise ValueError("Timeline proof requires an empty spool and aligned current definitions")
    timestamp_column = definitions[0].timestamp_column
    normalize = timestamp_normalizer(table, timestamp_column)
    ordinal = 0
    try:
        with closing(batches):
            for batch in batches:
                check_cancel()
                names = batch.schema.names
                lowered = {name.casefold(): name for name in names}
                if len(lowered) != len(names):
                    raise ValueError("Timeline source column names are ambiguous")

                def column(name, *, numeric=False):
                    resolved = name if name in names else lowered.get(name.casefold())
                    if resolved is None:
                        raise ValueError("Timeline source definition column is absent")
                    values = batch.column(resolved)
                    if numeric and (
                        pa.types.is_integer(values.type)
                        or pa.types.is_floating(values.type)
                        or pa.types.is_boolean(values.type)
                    ):
                        return values.to_numpy(zero_copy_only=False)
                    return values.to_pylist()

                if not batch.num_rows:
                    continue
                identities = [column(name) for name in identity_columns]
                timestamps = column(timestamp_column)
                digests = timeline_row_digests(
                    [
                        column(item.value_column, numeric=item.value_type == "number")
                        for item in definitions
                    ],
                    [item.value_type for item in definitions],
                    source_values=True,
                    check_cancel=check_cancel,
                )
                rows = []
                for index, digest in enumerate(digests):
                    instant = normalize(timestamps[index])
                    identity = json.dumps(
                        [identity_cell(values[index]) for values in identities],
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    rows.append(
                        (
                            identity,
                            None if instant is None else int(_timestamp_micros(instant)),
                            ordinal,
                            digest,
                        )
                    )
                    ordinal += 1
                spool.append(rows)
                yield batch
        check_cancel()
        if not source_audit.get("complete") or source_audit.get("matching_rows") != ordinal:
            raise ValueError("Timeline logical source was not fully verified")
        spool.seal()
    except BaseException:
        spool.failed = True
        raise


def collect_timeline_evidence(batches, **kwargs):
    """Collect evidence when no additional source consumer is needed."""
    for _ in iter_timeline_evidence_batches(batches, **kwargs):
        pass
    return {"observations": kwargs["spool"].rows, "properties": len(kwargs["definitions"])}
