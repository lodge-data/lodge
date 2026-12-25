from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace

import duckdb
import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _EntityEndpointRef,
    _json_safe_scalar,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    native_aggregate_relationships,
    native_relationship_dimensions,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_rows import (
    can_compile_new_bundled_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.native_relationship_sql import (
    concat_name,
    sql_literal,
    uuid5_sql,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    bundled_relationship_evidence_identity,
    stable_bundled_relationship_id,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.target_hydration import (
    _row_key_from_identity_json,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


@pytest.mark.parametrize(
    "namespace,name",
    [
        (uuid.UUID("b787d8f5-f1c2-5d98-97a3-f066eab589e7"), "::main:a:b:type"),
        (uuid.UUID("f37a31b5-abfa-57b3-91e1-101839742f65"), "关系:colon::row:α,β"),
        (uuid.UUID(int=0), "2026-09-04T23:59:59.999999+00:00"),
    ],
)
def test_duckdb_uuid5_is_byte_exact(namespace: uuid.UUID, name: str) -> None:
    expression = uuid5_sql(namespace, sql_literal(name))
    actual = duckdb.connect().execute(f"SELECT {expression}").fetchone()[0]
    assert actual == uuid.uuid5(namespace, name)


def test_uuid_name_concatenation_preserves_colons_unicode_and_empty_tenant() -> None:
    expression = concat_name("", "项目", sql_literal("kind:with:colons"))
    actual = duckdb.connect().execute(f"SELECT {expression}").fetchone()[0]
    assert actual == ":项目:kind:with:colons"


@pytest.mark.parametrize(
    "value",
    [1.5, True, None, "关系:α", date(2026, 9, 4), datetime(2026, 9, 4, 1, 2, 3)],
)
def test_requested_target_row_key_matches_target_hydration_for_typed_values(value) -> None:
    datatable_id = uuid.uuid4()
    identity = {"target": _json_safe_scalar(value)}
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"), default=str)
    assert _row_key_from_identity_json(datatable_id, encoded) == _row_key(datatable_id, identity)


def test_ineligible_shape_does_not_open_arrow_reader() -> None:
    reads = 0

    def arrow_reader(columns):
        nonlocal reads
        reads += 1
        yield pa.table({column: ["x"] for column in columns})

    rows = RowSource(
        count=1,
        columns=["id", "target", "from"],
        factory=lambda: iter(()),
        arrow_columns_factory=arrow_reader,
    )
    result = SimpleNamespace(scratch=object(), row_count=0)
    resolved = SimpleNamespace(join_targets=None, relationship={"source_columns": ["target"]})

    result.scratch = None
    assert not native_aggregate_relationships.compile_native_aggregate_relationship_rows(
        rows=rows,
        mapping=SimpleNamespace(),
        validation=MappingValidation(
            entity_type="thing",
            identity_columns=["id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
        ),
        projection_envelope=SimpleNamespace(),
        relationship_projection_envelope=SimpleNamespace(),
        resolved_relationship_mappings=[resolved],
        result=result,
        progress_callback=None,
        drain_batch=None,
    )
    assert reads == 0


def test_native_source_spool_opens_arrow_reader_exactly_once() -> None:
    reads = 0

    def arrow_reader(columns):
        nonlocal reads
        reads += 1
        yield pa.table({column: ["a", "b"] for column in columns})
        yield pa.table({column: ["c"] for column in columns})

    rows = RowSource(
        count=3,
        columns=["id", "target", "unused_wide_payload"],
        factory=lambda: iter(()),
        arrow_columns_factory=arrow_reader,
    )
    store = NativeReductionStore(rows, ["id", "target"], materialize=False, disk_backed=False)
    try:
        store.execute("CREATE TABLE lodge_materialized_source AS SELECT * FROM lodge_source")
        store.release_registered_source()
        store.execute("ALTER TABLE lodge_materialized_source RENAME TO lodge_source")
        assert store.execute("SELECT count(*) FROM lodge_source").fetchone()[0] == 3
        assert reads == 1
    finally:
        store.close()


class _DuckStore:
    def __init__(self) -> None:
        self.connection = duckdb.connect()
        self.readers = set()

    def execute(self, statement: str, *, connection=None):
        return (connection or self.connection).execute(statement)

    def additional_connection(self):
        reader = self.connection.cursor()
        self.readers.add(reader)
        return reader

    def close_connection(self, reader):
        self.readers.remove(reader)
        reader.close()

    def column_type(self, column: str) -> str:
        rows = self.connection.execute("DESCRIBE lodge_source").fetchall()
        return next(kind for name, kind, *_rest in rows if name == column)

    def column_arrow_type(self, _column: str):
        return pa.string()


def _compile_fixture(valid_from: str) -> tuple[_DuckStore, SimpleNamespace, SimpleNamespace]:
    store = _DuckStore()
    store.execute(
        "CREATE TABLE lodge_source(id VARCHAR, target VARCHAR, valid_from VARCHAR, "
        "valid_to VARCHAR)"
    )
    store.execute(
        f"INSERT INTO lodge_source VALUES ('source:α', 'target:关系', '{valid_from}', "
        "'2026-09-04T23:59:59.999999Z')"
    )
    source_id = uuid.UUID("cccccccc-0000-4000-8000-000000000022")
    target_id = uuid.UUID("cccccccc-0000-4000-8000-000000000023")
    store.execute(
        f"CREATE TABLE lodge_source_entities AS SELECT 'source:α' id, 'row:null::α' row_key, "
        f"'{source_id}' source_entity_id"
    )
    store.execute(
        f"CREATE TABLE lodge_targets_0 AS SELECT 'target:关系' \"target\", "
        f"'{target_id}' target_entity_id"
    )
    mapping = SimpleNamespace(
        id=uuid.UUID("cccccccc-0000-4000-8000-000000000002"),
        project_id=uuid.UUID("cccccccc-0000-4000-8000-000000000008"),
    )
    envelope = SimpleNamespace(tenant_id=None, project_branch_id=None)
    resolved = SimpleNamespace(
        join_targets=None,
        relationship={
            "source_columns": ["target"],
            "relationship_type": "unicode:关系",
            "valid_from_column": "valid_from",
            "valid_to_column": "valid_to",
        },
    )
    validation = MappingValidation(
        entity_type="source",
        identity_columns=["id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
    )
    native_aggregate_relationships._compile_mapping(
        store,
        ordinal=0,
        resolved=resolved,
        mapping=mapping,
        validation=validation,
        relationship_projection_envelope=envelope,
    )
    return store, mapping, envelope


def test_compile_executes_once_with_exact_ids_unicode_colons_null_and_times() -> None:
    store, mapping, envelope = _compile_fixture("2026-09-04T01:02:03+02:00")
    assert native_aggregate_relationships._validate_observations(store) == 1
    row = store.execute(
        "SELECT source_entity_id, target_entity_id, relationship_id, evidence_id, "
        "row_key, valid_from, valid_to FROM lodge_relationship_observations"
    ).fetchone()
    source_id, target_id = map(uuid.UUID, row[:2])
    expected_relationship = stable_bundled_relationship_id(
        tenant_id=None,
        project_id=mapping.project_id,
        project_branch_id=envelope.project_branch_id,
        from_entity_id=source_id,
        to_entity_id=target_id,
        relationship_type="unicode:关系",
    )
    expected_evidence, _ = bundled_relationship_evidence_identity(
        relationship_id=expected_relationship,
        mapping_id=mapping.id,
        row_key="row:null::α",
        source_columns=["target"],
    )
    assert row[2] == expected_relationship
    assert row[3] == expected_evidence
    assert row[5].astimezone(UTC).isoformat() == "2026-09-03T23:02:03+00:00"
    assert row[6].astimezone(UTC).isoformat() == "2026-09-04T23:59:59.999999+00:00"


@pytest.mark.parametrize("distinct", [2, 5001])
def test_target_key_stage_is_proportional_to_source_distinct_not_source_rows(
    monkeypatch: pytest.MonkeyPatch,
    distinct: int,
) -> None:
    store = _DuckStore()
    store.execute(
        f"CREATE TABLE lodge_source AS SELECT 'g' || CAST(i % {distinct} AS VARCHAR) "
        "AS game_id FROM range(100001) source(i)"
    )
    copied: list[str] = []

    def capture_copy(_session, *, rows, **_kwargs):
        copied.extend(row[0] for row in rows)
        return len(rows)

    monkeypatch.setattr(native_relationship_dimensions, "copy_insert_text_rows", capture_copy)
    source_rows = RowSource(
        count=100_001,
        columns=["game_id"],
        factory=lambda: iter(()),
        stage_timings={},
    )
    resolved = SimpleNamespace(
        relationship={
            "source_columns": ["game_id"],
            "target_identity_columns": ["game_id"],
        },
        target_mapping=SimpleNamespace(datatable_id=uuid.uuid4()),
        target_identity_types={},
    )
    count = native_relationship_dimensions._create_requested_targets(
        store,
        ordinal=0,
        resolved=resolved,
        source_columns=("game_id",),
        source_rows=source_rows,
        temporary_key_table="tmp_tabular_target_row_keys_" + "0" * 32,
        result=SimpleNamespace(scratch=SimpleNamespace(session=object())),
    )
    assert count == distinct
    assert len(set(copied)) == len(copied) == distinct
    assert store.execute("SELECT count(*) FROM lodge_requested_targets_0").fetchone()[0] == distinct
    assert not store.readers


@pytest.mark.parametrize("failure_stage", ["none", "copy", "write"])
def test_target_reader_cleanup_preserves_primary_failure(monkeypatch, failure_stage):
    store = _DuckStore()
    store.execute(
        "CREATE TABLE lodge_source AS SELECT 'g' || CAST(i AS VARCHAR) AS game_id "
        "FROM range(5001) source(i)"
    )
    primary = RuntimeError("stage failed")
    cleanup = ValueError("reader cleanup failed")
    close = store.close_connection
    execute = store.execute

    def fail_close(reader):
        close(reader)
        raise cleanup

    def copy(_session, *, rows, **_kwargs):
        if failure_stage == "copy":
            raise primary
        return len(rows)

    def fail_write(statement, *, connection=None):
        if failure_stage == "write" and statement.startswith("CREATE TABLE lodge_requested"):
            raise primary
        return execute(statement, connection=connection)

    monkeypatch.setattr(store, "close_connection", fail_close)
    monkeypatch.setattr(store, "execute", fail_write)
    monkeypatch.setattr(native_relationship_dimensions, "copy_insert_text_rows", copy)
    resolved = SimpleNamespace(
        relationship={"target_identity_columns": ["game_id"]},
        target_mapping=SimpleNamespace(datatable_id=uuid.uuid4()),
        target_identity_types={},
    )
    with pytest.raises(RuntimeError if failure_stage != "none" else ValueError) as caught:
        native_relationship_dimensions._create_requested_targets(
            store,
            ordinal=0,
            resolved=resolved,
            source_columns=("game_id",),
            source_rows=RowSource(count=5001, columns=["game_id"], factory=lambda: iter(())),
            temporary_key_table="tmp_tabular_target_row_keys_" + "0" * 32,
            result=SimpleNamespace(scratch=SimpleNamespace(session=object())),
        )
    assert caught.value is (primary if failure_stage != "none" else cleanup)
    if failure_stage != "none":
        assert "lodge native cleanup also failed: ValueError" in primary.__notes__
    assert not store.readers
    store.connection.close()


def test_target_key_temp_table_drops_when_resolution_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[str] = []

    class Session:
        def execute(self, statement, _params=None):
            statements.append(str(statement))

    def fail(*_args, **_kwargs):
        raise RuntimeError("resolver failed")

    monkeypatch.setattr(native_relationship_dimensions, "_create_requested_targets", fail)
    with pytest.raises(RuntimeError, match="resolver failed"):
        native_relationship_dimensions.create_targets(
            SimpleNamespace(),
            ordinal=0,
            resolved=SimpleNamespace(relationship={"source_columns": ["game_id"]}),
            result=SimpleNamespace(scratch=SimpleNamespace(session=Session())),
            projection_envelope=SimpleNamespace(),
            source_rows=RowSource(count=0, columns=[], factory=lambda: iter(())),
        )
    assert statements[0].startswith("CREATE TEMPORARY TABLE")
    assert statements[-1].startswith("DROP TABLE IF EXISTS")


def test_join_matches_transfer_and_compile_as_arrow_not_per_source_python() -> None:
    relationship = {
        "source_columns": ["person_id"],
        "join_source_columns": ["person_id"],
        "join_target_columns": ["game_id"],
        "target_identity_columns": ["game_id"],
        "relationship_type": "appeared:in",
        "valid_from_column": "started",
        "valid_to_column": "ended",
        "join_table_id": str(uuid.uuid4()),
    }
    join_store = JoinTargetStore({0: relationship})
    try:
        join_store.add_join_rows(
            [0],
            [
                {
                    "person_id": "p1",
                    "game_id": "g1",
                    "started": "2026-01-01",
                    "ended": "2026-01-02",
                }
            ],
        )
        join_store.add_source_key([0], 0, ["p1"])
        join_store.build()
        cursor = join_store.cursor(0)
        identity_hash, _identity_json = next(cursor.identity_batches())[0]
        cursor.add_target_entities(
            [
                (
                    identity_hash,
                    _EntityEndpointRef(id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=None),
                )
            ]
        )
        native = _DuckStore()
        native.execute(
            'CREATE TABLE lodge_source(person_id VARCHAR, "__lodge_prepare_ordinal" BIGINT)'
        )
        native.execute("INSERT INTO lodge_source VALUES ('p1', 0)")
        source_entity = uuid.uuid4()
        native.execute(
            f"CREATE TABLE lodge_source_entities AS SELECT 'p1' person_id, 'row:p1' row_key, "
            f"'{source_entity}' source_entity_id"
        )
        rows = RowSource(count=1, columns=["person_id"], factory=lambda: iter(()))
        resolved = SimpleNamespace(join_targets=cursor, relationship=relationship)
        native_relationship_dimensions.create_join_targets(
            native, ordinal=0, resolved=resolved, source_rows=rows
        )
        mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
        envelope = SimpleNamespace(tenant_id=None, project_branch_id=None)
        native_aggregate_relationships._compile_mapping(
            native,
            ordinal=0,
            resolved=resolved,
            mapping=mapping,
            validation=MappingValidation(
                entity_type="person",
                identity_columns=["person_id"],
                name_column=None,
                property_mappings=[],
                relationship_mappings=[],
            ),
            relationship_projection_envelope=envelope,
        )
        assert native_aggregate_relationships._validate_observations(native) == 1
        start, end = native.execute(
            "SELECT valid_from, valid_to FROM lodge_relationship_observations"
        ).fetchone()
        assert start.astimezone(UTC).date().isoformat() == "2026-01-01"
        assert end.astimezone(UTC).date().isoformat() == "2026-01-02"
    finally:
        join_store.close()


def test_join_table_shape_is_admitted_to_native_compiler() -> None:
    branch_id = None
    resolved = SimpleNamespace(
        target_mapping=SimpleNamespace(id=uuid.uuid4()),
        join_targets=object(),
        direct_target_entities_by_identity=None,
        relationship={
            "join_table_id": str(uuid.uuid4()),
            "unresolved_target_policy": "skip",
        },
    )
    assert can_compile_new_bundled_rows(
        relationship_ledger_mode="bundled",
        validation=MappingValidation(
            entity_type="person",
            identity_columns=["id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[resolved.relationship],
            property_provenance_mode="row",
        ),
        mapping_id=uuid.uuid4(),
        projection_envelope=SimpleNamespace(project_branch_id=branch_id),
        relationship_projection_envelope=SimpleNamespace(project_branch_id=branch_id),
        relationship_projection_enabled=True,
        resolved_relationship_mappings=[resolved],
        ts_shadow_by_row_key=None,
        priors_owned_by_branch=lambda: True,
    )
