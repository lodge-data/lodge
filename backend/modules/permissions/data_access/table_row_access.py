"""Worker backfills for exact-table row rules, with atomic source-head publication."""

from __future__ import annotations

import json
import secrets
import tempfile
import uuid
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.access.files import FILE_ACCESS_KEY, summarize_tuple_column
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN, RowProvenance
from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN, is_internal_column
from backend.core.tables.storage.archive_stream import open_archive_arrow_stream
from backend.core.tables.storage.parquet import put_parquet_file
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.common import (
    _acquire_datatable_write_lock,
    _assert_datatable_write_scope,
    _build_transaction_key,
)
from backend.core.tables.transactions.row_rewrite import RewrittenFile, publish_native_rewrite
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.rule_store import StoredRule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.table_row_authority import RowRuleAuthority
from backend.modules.permissions.data_access.table_row_preview import (
    preview_table_row_rule as preview_table_row_rule,
)
from backend.modules.permissions.data_access.table_row_rules import evaluate_table_row_rule
from backend.workers.access_context import require_system_access

if TYPE_CHECKING:
    import pyarrow as pa

    from backend.modules.permissions.data_access.governance_rules import Progress


class TableRowsChanged(RuntimeError):
    """A source or rule changed while its replacement files were being prepared."""


def row_signer(session: Session, project_id: uuid.UUID, table_id: uuid.UUID) -> RowProvenance:
    require_system_access()
    if not session.scalar(text("SELECT lodge_private.history_caller_is_privileged()")):
        raise PermissionError("Row governance requires the system database pool")
    session.execute(
        text(
            "INSERT INTO lodge_private.table_row_signing_keys(project_id,secret) "
            "VALUES (:p,:secret) "
            "ON CONFLICT (project_id) DO NOTHING"
        ),
        {"p": project_id, "secret": secrets.token_bytes(32)},
    )
    secret = session.scalar(
        text("SELECT secret FROM lodge_private.table_row_signing_keys WHERE project_id=:p"),
        {"p": project_id},
    )
    logical = session.scalar(
        text(
            "SELECT coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances "
            "WHERE project_id=:p AND asset_kind='datatable' AND asset_id=:t),CAST(:t AS uuid))"
        ),
        {"p": project_id, "t": table_id},
    )
    return RowProvenance(project_id, logical, bytes(secret))


def _tuple_ids(session: Session, project: uuid.UUID, requirements: list[Any]) -> list[str | None]:
    rows = session.execute(
        text(
            "SELECT item.ordinality, lodge_intern_access_tuple(:p,item.value->'scopes',"
            "ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(item.value->'markings'))) "
            "FROM jsonb_array_elements(CAST(:items AS jsonb)) "
            "WITH ORDINALITY item(value,ordinality) "
            "ORDER BY item.ordinality"
        ),
        {"p": project, "items": json.dumps([r.canonical() for r in requirements])},
    )
    return [str(identifier) if identifier else None for _index, identifier in rows]


def _combine(session: Session, project: uuid.UUID, sources: list[dict]) -> list[str | None]:
    values = [sorted(set(source.get("read", {}).values())) for source in sources]
    unique = list(dict.fromkeys(tuple(value) for value in values))
    combined = session.execute(
        text(
            "SELECT item.ordinality,lodge_combine_access_tuples(:p,"
            "ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(item.value))) "
            "FROM jsonb_array_elements(CAST(:items AS jsonb)) "
            "WITH ORDINALITY item(value,ordinality) "
            "ORDER BY item.ordinality"
        ),
        {"p": project, "items": json.dumps(unique)},
    )
    lookup = {unique[index - 1]: str(value) if value else None for index, value in combined}
    return [lookup[tuple(value)] for value in values]


def classify_row_batch(
    session: Session,
    project_id: uuid.UUID,
    signer: RowProvenance,
    batch: "pa.Table",
    rule_id: uuid.UUID,
    stored: StoredRule | None,
    resolver: KeyResolver,
    authority: RowRuleAuthority | None = None,
) -> "pa.Table":
    """Replace one source's contribution and preserve every other authenticated source."""
    import pyarrow as pa

    rows = batch.to_pylist()
    previous = [signer.sources(row) for row in rows]
    expected = _combine(session, project_id, previous)
    if any(
        row.get(ACCESS_TUPLE_COLUMN) != value for row, value in zip(rows, expected, strict=True)
    ):
        raise PermissionError("Stored row access does not match its contribution evidence")
    sources = [{op: dict(parts) for op, parts in source.items()} for source in previous]
    owner = f"rule:{rule_id}"
    removed = {
        component[owner]
        for source in sources
        for component in source.values()
        if owner in component
    }
    assigned: set[str] = set()
    for source in sources:
        for operation in list(source):
            source[operation].pop(owner, None)
            if not source[operation]:
                del source[operation]
    if stored is not None:
        rule = stored.rule
        assert isinstance(rule, ClassificationRule)
        raw_rows = [{k: v for k, v in row.items() if not is_internal_column(k)} for row in rows]
        tuples = _tuple_ids(session, project_id, evaluate_table_row_rule(rule, raw_rows, resolver))
        for source, tuple_id in zip(sources, tuples, strict=True):
            if tuple_id is not None:
                assigned.add(tuple_id)
                for operation in rule.operations:
                    source.setdefault(operation, {})[owner] = tuple_id
    if authority is not None:
        authority.check(assigned, removed)
    # Validate that the stored effective stamp has not been edited independently
    # of its authenticated contribution ledger before replacing it.
    for row in rows:
        if not row.get(INTERNAL_ROW_ID_COLUMN):
            row[INTERNAL_ROW_ID_COLUMN] = str(uuid.uuid4())
    effective = _combine(session, project_id, sources)
    stamped = [signer.stamp(row, source) for row, source in zip(rows, sources, strict=True)]
    table = batch.drop_columns(
        [
            name
            for name in (ACCESS_TUPLE_COLUMN, ROW_PROVENANCE_COLUMN, INTERNAL_ROW_ID_COLUMN)
            if name in batch.column_names
        ]
    )
    table = table.append_column(
        INTERNAL_ROW_ID_COLUMN,
        pa.array([row[INTERNAL_ROW_ID_COLUMN] for row in rows], type=pa.string()),
    )
    return table.append_column(
        ACCESS_TUPLE_COLUMN, pa.array(effective, type=pa.string())
    ).append_column(ROW_PROVENANCE_COLUMN, pa.array(stamped, type=pa.string()))


def _source_state(session: Session, table_id: uuid.UUID) -> tuple[Any, tuple]:
    head = session.execute(
        text(
            "SELECT live_transaction_id,columns,storage_format,archived_parquet_key,"
            "archived_at,project_branch_id,tenant_id FROM data_tables WHERE id=:id"
        ),
        {"id": table_id},
    ).one()
    files = tuple(
        session.execute(
            text(
                "SELECT id,parquet_object_key,content,row_count FROM data_table_files "
                "WHERE datatable_id=:id AND end_transaction_id IS NULL ORDER BY id"
            ),
            {"id": table_id},
        ).all()
    )
    return head, files


def _rewrite(
    session: Session,
    project: uuid.UUID,
    table_id: uuid.UUID,
    rule_id: uuid.UUID,
    stored: StoredRule | None,
    progress: "Progress",
) -> dict[str, Any]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    require_system_access()
    if progress.fence is None:
        raise PermissionError("Row rule publication needs a current worker lease fence")
    authority = RowRuleAuthority(session, project, progress.initiator_id)
    table = session.get(DataTable, table_id)
    if table is None or table.project_id != project:
        return {"scanned": 0, "tables": 0}
    _assert_datatable_write_scope(table)
    before = _source_state(session, table_id)
    transaction = uuid.uuid4()
    signer = row_signer(session, project, table_id)
    resolver = KeyResolver(session, project)
    schema = [
        column
        for column in table.columns or []
        if column.get("name")
        not in {ACCESS_TUPLE_COLUMN, ROW_PROVENANCE_COLUMN, INTERNAL_ROW_ID_COLUMN}
    ] + [
        {"name": name, "type": "TEXT"}
        for name in (INTERNAL_ROW_ID_COLUMN, ACCESS_TUPLE_COLUMN, ROW_PROVENANCE_COLUMN)
    ]
    files: list[RewrittenFile] = []
    scanned = 0
    archive_key = None
    if table.archived_parquet_key:
        from backend.core.tables.storage.archive import _build_parquet_key

        archive_key = _build_parquet_key(project, table_id)
    with (
        datatable_storage_scope(table.tenant_id),
        tempfile.TemporaryDirectory() as scratch,
        ExitStack() as archive_context,
    ):
        archive_writer = None
        archive_path = Path(scratch) / "archive.parquet"
        iceberg_stage = None
        if table.storage_format == "iceberg":
            from backend.core.tables.transactions.row_rewrite_iceberg import IcebergRowStage

            iceberg_stage = IcebergRowStage(table)
        source = (
            open_archive_arrow_stream(table, governor=ReadGovernor.system())
            if table.live_transaction_id is None and table.archived_parquet_key
            else open_datatable_arrow_stream(session, table)
        )
        with source as stream:
            output_schema = pa.schema(
                [
                    field
                    for field in stream.physical_schema
                    if field.name
                    not in {INTERNAL_ROW_ID_COLUMN, ACCESS_TUPLE_COLUMN, ROW_PROVENANCE_COLUMN}
                ]
            )
            for name in (INTERNAL_ROW_ID_COLUMN, ACCESS_TUPLE_COLUMN, ROW_PROVENANCE_COLUMN):
                if name not in output_schema.names:
                    output_schema = output_schema.append(pa.field(name, pa.string()))
            batches = stream.iter_batches(max_batch_rows=4096, target_batch_bytes=8 * 1024 * 1024)
            for batch in batches:
                output = classify_row_batch(
                    session, project, signer, batch, rule_id, stored, resolver, authority
                )
                if archive_key:
                    if archive_writer is None:
                        archive_writer = archive_context.enter_context(
                            pq.ParquetWriter(archive_path, output.schema)
                        )
                    archive_writer.write_table(output)
                path = Path(scratch) / "rows.parquet"
                pq.write_table(output, path)
                if iceberg_stage is None:
                    key = _build_transaction_key(project, table_id, uuid.uuid4())
                    size = put_parquet_file(path, key)
                else:
                    key, size = iceberg_stage.put(path)
                summary = summarize_tuple_column(output)
                files.append(
                    RewrittenFile(
                        key,
                        output.num_rows,
                        size,
                        {FILE_ACCESS_KEY: summary.as_metadata() if summary else None},
                    )
                )
                path.unlink()
                scanned += output.num_rows
                if not progress.step(scanned):
                    return {"cancelled": True, "scanned": scanned}
            if not files:
                path = Path(scratch) / "rows.parquet"
                pq.write_table(output_schema.empty_table(), path)
                if iceberg_stage is None:
                    key = _build_transaction_key(project, table_id, uuid.uuid4())
                    size = put_parquet_file(path, key)
                else:
                    key, size = iceberg_stage.put(path)
                files.append(
                    RewrittenFile(
                        key, 0, size, {FILE_ACCESS_KEY: {"tuples": [], "open_rows": True}}
                    )
                )
        if archive_key:
            archive_context.close()
            if archive_writer is None:
                pq.write_table(output_schema.empty_table(), archive_path)
            put_parquet_file(archive_path, archive_key)
            if not progress.step(scanned):
                return {"cancelled": True, "scanned": scanned}
    from backend.modules.permissions.data_access.governance_rules import _rule_is_current

    if stored is not None and not _rule_is_current(session, project, stored):
        raise TableRowsChanged("The row rule changed while its rows were being prepared")
    _acquire_datatable_write_lock(session, table_id)
    session.refresh(table)
    if _source_state(session, table_id) != before:
        raise TableRowsChanged("The table changed while its row rules were being prepared")
    if not progress.fence():
        return {"cancelled": True, "scanned": scanned}
    authority.fence()
    if table.storage_format == "iceberg":
        from backend.core.tables.transactions.row_rewrite_iceberg import publish_iceberg_rewrite

        publish_iceberg_rewrite(
            session, table, transaction, files, schema, output_schema, archive_key=archive_key
        )
    else:
        publish_native_rewrite(
            session,
            table,
            transaction,
            files,
            schema,
            idempotency_key=f"access-rule:{rule_id}:{transaction}",
            archive_key=archive_key,
        )
    # This rewrite preserves every row value and authenticated independent
    # contribution. Carry forward only other rules certified for its exact
    # input head; an unrelated raw rewrite must never gain that certification.
    session.execute(
        text(
            "UPDATE lodge_private.table_row_rule_targets SET transaction_id=:tx "
            "WHERE project_id=:p AND table_id=:t AND transaction_id=:previous"
        ),
        {"p": project, "t": table_id, "tx": transaction, "previous": before[0][0]},
    )
    if stored is None:
        session.execute(
            text(
                "DELETE FROM lodge_private.table_row_rule_targets "
                "WHERE project_id=:p AND table_id=:t AND rule_id=:r"
            ),
            {"p": project, "t": table_id, "r": rule_id},
        )
    else:
        session.execute(
            text(
                "INSERT INTO lodge_private.table_row_rule_targets "
                "(project_id,table_id,rule_id,applied_version,transaction_id) "
                "VALUES (:p,:t,:r,:v,:tx) "
                "ON CONFLICT (project_id,table_id,rule_id) DO UPDATE SET "
                "applied_version=excluded.applied_version,transaction_id=excluded.transaction_id"
            ),
            {"p": project, "t": table_id, "r": rule_id, "v": stored.version, "tx": transaction},
        )
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.classification import clear_pending

    clear_pending(session, project, AssetKind.DATATABLE, [table_id], rule_id=rule_id)
    return {"scanned": scanned, "tables": 1}


def apply_table_row_rule(
    session: Session,
    project_id: uuid.UUID,
    stored_rule: StoredRule,
    progress: "Progress",
) -> dict[str, Any]:
    rule = stored_rule.rule
    if (
        not isinstance(rule, ClassificationRule)
        or rule.target != "table_rows"
        or rule.table_id is None
    ):
        raise ValueError("An exact table row rule is required")
    require_system_access()
    from backend.modules.permissions.data_access.table_row_targets import row_rule_tables

    instances = row_rule_tables(session, project_id, rule.table_id)
    scanned = 0
    for index, (table_id, branch_id) in enumerate(instances):
        base = scanned
        scoped_progress = replace(progress, report=lambda count: progress.report(base + count))
        with selected_branch_scope(branch_id):
            result = _rewrite(
                session, project_id, table_id, stored_rule.id, stored_rule, scoped_progress
            )
            scanned += result["scanned"]
            if result.get("cancelled"):
                return {"cancelled": True, "scanned": scanned}
            if index + 1 < len(instances) and not progress.step(scanned):
                return {"cancelled": True, "scanned": scanned}
    return {"scanned": scanned, "tables": len(instances)}


def withdraw_table_row_rule(
    session: Session,
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    progress: "Progress",
) -> dict[str, Any]:
    targets = list(
        session.execute(
            text(
                "SELECT r.table_id,t.project_branch_id FROM lodge_private.table_row_rule_targets r "
                "JOIN data_tables t ON t.id=r.table_id AND t.project_id=r.project_id "
                "WHERE r.project_id=:p AND r.rule_id=:r ORDER BY r.table_id"
            ),
            {"p": project_id, "r": rule_id},
        )
    )
    scanned = 0
    for index, (table_id, branch_id) in enumerate(targets):
        base = scanned
        scoped_progress = replace(progress, report=lambda count: progress.report(base + count))
        with selected_branch_scope(branch_id):
            result = _rewrite(session, project_id, table_id, rule_id, None, scoped_progress)
            scanned += result["scanned"]
            if result.get("cancelled"):
                return {"cancelled": True, "scanned": scanned}
            if index + 1 < len(targets) and not progress.step(scanned):
                return {"cancelled": True, "scanned": scanned}
    return {"scanned": scanned, "tables": len(targets)}
