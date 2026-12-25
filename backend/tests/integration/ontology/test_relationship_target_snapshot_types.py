"""Physical target schemas preserve relationship identities despite stale catalog types."""

import uuid

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.scope import TableAccessScope
from backend.core.tables.transactions import change_rows
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    target_column_types,
)
from backend.tests.integration.ontology import (
    test_relationship_target_identity_types as lookup_tests,
)


def _snapshot(session, table, schema, storage, tmp_path):
    key = f"{uuid.uuid4()}.parquet"
    path = tmp_path / key
    pq.write_table(pa.Table.from_pylist([], schema=schema), path)
    storage.put(key, path.read_bytes())
    tx = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=table.tenant_id,
        project_branch_id=table.project_branch_id,
        transaction_type="snapshot",
        parquet_object_key=key,
        committed_at=utcnow(),
        schema_snapshot=table.columns,
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(tx)
    session.flush()
    session.add(
        DataTableFile(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            project_branch_id=table.project_branch_id,
            content="data",
            parquet_object_key=key,
            begin_transaction_id=tx.id,
            row_count=0,
            file_order=0,
        )
    )
    table.live_transaction_id = tx.id
    session.add(table)
    session.flush()
    return tx


@pytest.mark.parametrize("windowed", [False, True])
@pytest.mark.parametrize(
    "target_type,source_type",
    [
        ("BIGINT", pa.int64()),
        ("BIGINT", pa.float64()),
        ("DOUBLE", pa.float64()),
    ],
)
def test_stale_text_catalog_uses_footer_in_every_relationship_path(
    db_session,
    project,
    monkeypatch,
    tmp_path,
    windowed,
    target_type,
    source_type,
):
    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    original = lookup_tests.source_mapping
    original_prepare = lookup_tests.targets._prepare_relationship_target_resolvers
    tables = []

    def source_mapping(*args, **kwargs):
        table, mapping = original(*args, **kwargs)
        tables.append((table, mapping))
        return table, mapping

    def prepare(session, **kwargs):
        table, mapping = tables[-1]
        table.columns = [{"name": "teamid", "type": "TEXT"}]
        physical = pa.float64() if target_type == "DOUBLE" else pa.int64()
        _snapshot(session, table, pa.schema([("teamid", physical)]), storage, tmp_path)
        return original_prepare(session, **kwargs)

    monkeypatch.setattr(lookup_tests, "source_mapping", source_mapping)
    monkeypatch.setattr(lookup_tests.targets, "_prepare_relationship_target_resolvers", prepare)
    lookup_tests.test_numeric_foreign_keys_resolve_declared_targets_in_all_lookup_paths(
        db_session,
        project,
        monkeypatch,
        windowed,
        target_type,
        source_type,
    )


def test_schema_cancellation_precedes_storage(db_session, project):
    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    table.live_transaction_id = uuid.uuid4()

    def cancel():
        raise InterruptedError("cancelled")

    with pytest.raises(InterruptedError, match="cancelled"):
        target_column_types(db_session, mapping, check=cancel)


def test_target_uses_materialized_snapshot_not_new_live_schema(
    db_session, project, monkeypatch, tmp_path
):
    from sqlmodel import select

    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun

    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    first = _snapshot(db_session, table, pa.schema([("id", pa.int64())]), storage, tmp_path)
    second = _snapshot(db_session, table, pa.schema([("id", pa.string())]), storage, tmp_path)
    original_file = db_session.exec(
        select(DataTableFile).where(DataTableFile.begin_transaction_id == first.id)
    ).one()
    original_file.end_transaction_id = second.id
    db_session.add(original_file)
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            project_branch_id=table.project_branch_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=first.id,
            schema_fingerprint="test",
            status="completed",
        )
    )
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            project_branch_id=table.project_branch_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=second.id,
            schema_fingerprint="test",
            status="queued",
        )
    )
    db_session.flush()

    table.columns = [{"name": "id", "type": "DOUBLE"}]

    def no_download(*args, **kwargs):
        raise AssertionError("schema resolution must read ranges, not a full object")

    monkeypatch.setattr(storage, "download_to", no_download)
    assert target_column_types(db_session, mapping)["id"] == "HUGEINT"
    assert target_column_types(db_session, mapping, datatable_id=table.id)["id"] == "TEXT"

    # A branch inherits the pinned Main snapshot until it starts its own run.

    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=name)
        for name in ("school-links", "other-links")
    ]
    db_session.add_all(branches)
    db_session.flush()
    with selected_branch_scope(branches[1].id):
        db_session.add(
            TabularOntologyMaterializationRun(
                tenant_id=table.tenant_id,
                project_id=table.project_id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                source_transaction_id=second.id,
                schema_fingerprint="test",
                status="failed",
            )
        )
        db_session.flush()
        with pytest.raises(ValueError, match="needs a successful materialization"):
            target_column_types(db_session, mapping)
    with selected_branch_scope(branches[0].id):
        assert target_column_types(db_session, mapping)["id"] == "HUGEINT"


def test_foreign_snapshot_is_rejected(db_session, project, monkeypatch, tmp_path):
    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    foreign, _ = lookup_tests.source_mapping(
        db_session, project, entity_type="other", identity_columns=["id"]
    )
    storage = LocalFilesystemBackend(tmp_path / "storage")
    tx = _snapshot(db_session, foreign, pa.schema([("id", pa.int64())]), storage, tmp_path)
    table.live_transaction_id = tx.id
    with pytest.raises(ValueError, match="outside table scope"):
        target_column_types(db_session, mapping)


def test_live_join_types_match_actual_arrow_reader(db_session, project, monkeypatch, tmp_path):
    from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
    from backend.core.tables.storage import parquet
    from backend.modules.ontology.tabular_mapping.materialization.target_schema import (
        arrow_identity_types,
    )

    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    _snapshot(db_session, table, pa.schema([("id", pa.int64())]), storage, tmp_path)
    table.columns = [{"name": "id", "type": "DOUBLE"}]
    db_session.add(table)
    db_session.flush()

    def fetch(key, path):
        with path.open("wb") as destination:
            return storage.download_to(key, destination)

    monkeypatch.setattr(parquet, "fetch_parquet_blob_to_path", fetch)
    with open_datatable_arrow_stream(db_session, table) as stream:
        expected = arrow_identity_types(stream.schema)
    assert expected == {"id": "DOUBLE"}
    assert target_column_types(db_session, mapping, datatable_id=table.id) == expected


def test_footer_fallback_supports_objects_larger_than_64_mib(
    db_session, project, monkeypatch, tmp_path
):
    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    tx = _snapshot(db_session, table, pa.schema([("id", pa.int64())]), storage, tmp_path)
    path = storage.root / tx.parquet_object_key
    original = path.read_bytes()
    footer_size = int.from_bytes(original[-8:-4], "little")
    footer_offset = len(original) - 8 - footer_size
    with path.open("wb") as out:
        out.write(original[:footer_offset])
        # Unreferenced padding preserves the valid footer and existing data offsets.
        for _ in range(65):
            out.write(bytes(1024 * 1024))
        out.write(original[footer_offset:])

    def unsupported(_key):
        raise NotImplementedError("legacy object format")

    monkeypatch.setattr(storage, "range_reader", unsupported)
    assert path.stat().st_size > 64 * 1024 * 1024
    assert target_column_types(db_session, mapping) == {"id": "HUGEINT"}


def test_missing_pinned_transaction_fails_explicitly(db_session, project):
    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    table.live_transaction_id = uuid.uuid4()
    with db_session.no_autoflush:
        with pytest.raises(ValueError, match="snapshot is missing"):
            target_column_types(db_session, mapping)


def test_self_target_uses_current_run_snapshot(db_session, project, monkeypatch, tmp_path):
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.modules.ontology.tabular_mapping.common import MappingValidation
    from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    previous = _snapshot(db_session, table, pa.schema([("id", pa.int64())]), storage, tmp_path)
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=previous.id,
            schema_fingerprint="test",
            status="completed",
        )
    )
    current = _snapshot(db_session, table, pa.schema([("id", pa.float64())]), storage, tmp_path)
    from sqlmodel import select

    old_file = db_session.exec(
        select(DataTableFile).where(DataTableFile.begin_transaction_id == previous.id)
    ).one()
    old_file.end_transaction_id = current.id
    db_session.add(old_file)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        source_transaction_id=current.id,
        schema_fingerprint="test",
        status="running",
    )
    relationship = {
        "source_columns": ["parent"],
        "target_identity_columns": ["id"],
        "target_mapping_id": str(mapping.id),
        "relationship_type": "parent",
        "unresolved_target_policy": "skip",
    }
    validation = MappingValidation(
        entity_type="venue",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[relationship],
    )
    resolved = lookup_tests.targets._prepare_relationship_target_resolvers(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        validation=validation,
        rows=RowSource.from_list([{"id": 1.0, "parent": 2.0}]),
        source_mapping=mapping,
        source_datatable=table,
        run=run,
    )
    assert resolved[0].target_identity_types["id"] == "DOUBLE"
    assert target_column_types(db_session, mapping)["id"] == "HUGEINT"
    from types import SimpleNamespace

    from backend.models.tables.tabular_ontology import EntityTabularContribution
    from backend.modules.ontology.tabular_mapping.materialization.target_hydration import (
        hydrate_relationship_target_cursors,
    )

    entity = lookup_tests.Entity(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        entity_type="venue",
        canonical_name="2",
    )
    db_session.add_all([entity, run])
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=run.id,
            entity_id=entity.id,
            row_key=lookup_tests._row_key(table.id, {"id": 2.0}),
            identity_values={"id": 2.0},
        )
    )
    db_session.flush()
    matches = []
    cursor = SimpleNamespace(
        identity_batches=lambda: iter([[("identity", '{"id":2}')]]),
        add_target_entities=matches.extend,
    )
    hydrate_relationship_target_cursors(
        db_session,
        cursors=[(cursor, mapping)],
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        target_identity_types_by_mapping={mapping.id: resolved[0].target_identity_types},
    )
    assert [(key, endpoint.id) for key, endpoint in matches] == [("identity", entity.id)]


@pytest.mark.parametrize("declared,expected", [("TEXT", "HUGEINT"), ("DOUBLE", "DOUBLE")])
def test_iceberg_schema_uses_pinned_reader_and_declared_merge(
    db_session,
    project,
    monkeypatch,
    tmp_path,
    declared,
    expected,
):
    from backend.core.tables.iceberg import reader as iceberg_reader

    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    table.columns = [{"name": "id", "type": declared}]
    storage = LocalFilesystemBackend(tmp_path / "storage")
    tx = _snapshot(db_session, table, pa.schema([("id", pa.int64())]), storage, tmp_path)
    tx.iceberg_snapshot_id = 123
    db_session.add(tx)
    db_session.flush()
    calls = []
    governor = ReadGovernor(TableAccessScope.viewer([]), frozenset())
    monkeypatch.setattr(ReadGovernor, "for_snapshot", lambda *args, **kwargs: governor)

    def reader(**kwargs):
        calls.append(kwargs)
        return pa.RecordBatchReader.from_batches(pa.schema([("id", pa.int64())]), [])

    monkeypatch.setattr(iceberg_reader, "iceberg_arrow_batch_reader", reader)
    assert target_column_types(db_session, mapping) == {"id": expected}
    assert calls == [
        {
            "project_id": table.project_id,
            "datatable_id": table.id,
            "tenant_id": table.tenant_id,
            "snapshot_id": 123,
            "row_cap": 0,
            "governor": governor,
        }
    ]


@pytest.mark.parametrize("status", ["completed_with_errors", "failed", "queued"])
@pytest.mark.parametrize("same_snapshot,same_schema", [(False, True), (True, False), (True, True)])
def test_partial_target_requires_certified_snapshot(
    db_session,
    project,
    monkeypatch,
    tmp_path,
    status,
    same_snapshot,
    same_schema,
):
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun

    table, mapping = lookup_tests.source_mapping(
        db_session, project, entity_type="venue", identity_columns=["id"]
    )
    mapping.name = "Venue roster of the owning project"
    db_session.add(mapping)
    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    first = _snapshot(db_session, table, pa.schema([("id", pa.int64())]), storage, tmp_path)
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=first.id,
            schema_fingerprint="test",
            status="completed",
        )
    )
    db_session.flush()
    second = _snapshot(db_session, table, pa.schema([("id", pa.float64())]), storage, tmp_path)
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=first.id if same_snapshot else second.id,
            schema_fingerprint="test" if same_schema else "changed-types",
            status=status,
            started_at=utcnow(),
            attempt_count=1,
        )
    )
    db_session.flush()
    if same_snapshot and same_schema:
        assert target_column_types(db_session, mapping) == {"id": "HUGEINT"}
    else:
        with pytest.raises(ValueError, match="needs a successful materialization") as refused:
            target_column_types(db_session, mapping)
        # The target may belong to another project: ids only, no name or run state.
        message = str(refused.value)
        assert str(mapping.id) in message
        assert mapping.name not in message
        assert status not in message
