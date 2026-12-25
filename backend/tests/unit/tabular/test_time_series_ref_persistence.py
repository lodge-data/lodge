from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.time_series import (
    TimeSeriesRefStage,
    _definition_fingerprint,
    finalize_time_series_property_ref_stage,
    prepare_time_series_property_ref_stage,
    write_time_series_property_refs_batch,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_sql import (
    time_series_source_ref_finalize_statement,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_sqlite import (
    finalize_sources_sqlite,
)
from backend.modules.ontology.timeseries.source_refs import _shadow_main_refs

pytestmark = pytest.mark.unit


class _Scratch:
    def __init__(self) -> None:
        self.generation = uuid.uuid4()
        self.seen: set[str] = set()

    def write_keys(self, _kind: str, entries: dict[str, bool]) -> set[str]:
        new_keys = set(entries).difference(self.seen)
        self.seen.update(entries)
        return new_keys


class _Session:
    def __init__(self) -> None:
        self._bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
        self._connection = SimpleNamespace(info={})
        self.executed: list[tuple[Any, dict[str, Any]]] = []

    def get_bind(self) -> Any:
        return self._bind

    def connection(self) -> Any:
        return self._connection

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        self.executed.append((statement, params or {}))
        return SimpleNamespace(
            rowcount=0,
            one=lambda: SimpleNamespace(candidate_count=0, affected_count=0),
        )

    def scalar(self, _statement: Any, _params: dict[str, Any] | None = None) -> int:
        return 0


def _validation(property_count: int) -> MappingValidation:
    return MappingValidation(
        entity_type="team",
        identity_columns=["team_id"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="time_series",
        time_series_properties=[
            {
                "property": f"stat_{index}",
                "timestamp_column": "game_date",
                "value_column": f"value_{index}",
                "value_type": "number",
            }
            for index in range(property_count)
        ],
        row_filter={"line_type": "offense"},
    )


def test_postgres_refs_stage_properties_once_and_defer_merge_to_finalize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copied: dict[str, list[dict[str, Any]]] = {}
    copy_calls: list[str] = []

    def fake_copy(_session: Any, **kwargs: Any) -> int:
        rows = list(kwargs["rows"])
        copied[kwargs["table_name"]] = rows
        copy_calls.append(kwargs["table_name"])
        return len(rows)

    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.time_series."
        "copy_insert_mapping_rows",
        fake_copy,
    )
    session = _Session()
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    datatable = SimpleNamespace(id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4())
    entity_ids = [uuid.uuid4() for _ in range(4)]

    validation = _validation(65)
    entities = [
        (entity_ids[0], {"team_id": "T1"}),
        (entity_ids[0], {"team_id": "T1"}),
        (entity_ids[1], {"team_id": "T2"}),
    ]
    stage = prepare_time_series_property_ref_stage(
        session,
        mapping=mapping,
        tenant_id=uuid.uuid4(),
        scratch=_Scratch(),
        validation=validation,
    )
    assert stage is not None
    write_time_series_property_refs_batch(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=validation,
        tenant_id=uuid.uuid4(),
        materialized_entities=entities,
        stage=stage,
    )
    write_time_series_property_refs_batch(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=validation,
        tenant_id=uuid.uuid4(),
        materialized_entities=entities,
        stage=stage,
    )

    statements = [str(statement) for statement, _params in session.executed]
    assert "CREATE TEMPORARY TABLE IF NOT EXISTS _ts_ref_properties" in statements[0]
    assert statements[1] == "TRUNCATE _ts_ref_properties"
    assert statements[2] == "ANALYZE _ts_ref_properties"
    assert len(copied["_ts_ref_properties"]) == 65
    assert [row["property_ordinal"] for row in copied["_ts_ref_properties"]] == list(range(65))
    assert copy_calls == ["_ts_ref_properties"]
    assert not any(
        "INSERT INTO entity_timeseries_property_refs" in statement for statement in statements
    )

    finalize_sql = str(time_series_source_ref_finalize_statement())
    assert "active_entities AS MATERIALIZED" in finalize_sql
    assert "write AS (INSERT INTO entity_timeseries_source_refs" in finalize_sql
    assert "RETURNING 1" in finalize_sql
    assert "candidate_count" in finalize_sql
    assert "ON CONFLICT (entity_id, mapping_id, project_branch_id" in finalize_sql


def test_sqlite_stage_collects_active_entities_without_postgres_scratch() -> None:
    session = _Session()
    session._bind.dialect.name = "sqlite"
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    datatable = SimpleNamespace(id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4())
    validation = _validation(1)

    stage = prepare_time_series_property_ref_stage(
        session,
        mapping=mapping,
        tenant_id=None,
        scratch=None,
        validation=validation,
    )
    assert stage is not None
    write_time_series_property_refs_batch(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=validation,
        tenant_id=None,
        materialized_entities=[
            (uuid.uuid4(), {"team_id": "T1"}),
            (uuid.uuid4(), {"team_id": "T2"}),
        ],
        stage=stage,
    )

    assert stage.sqlite_active_entities is not None
    assert len(stage.sqlite_active_entities) == 2


def test_property_reordering_keeps_the_same_definition_fingerprint() -> None:
    properties = _validation(2).time_series_properties
    assert _definition_fingerprint(properties) == _definition_fingerprint(
        list(reversed(properties))
    )


def test_partial_branch_source_keeps_unshadowed_main_properties() -> None:
    entity_id, mapping_id, branch_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    common = {
        "tenant_id": None,
        "project_id": uuid.uuid4(),
        "entity_id": entity_id,
        "mapping_id": mapping_id,
        "materialization_run_id": uuid.uuid4(),
        "datatable_id": uuid.uuid4(),
        "timestamp_column": "recorded_at",
        "value_type": "number",
        "identity_filter_key": "team:T1",
        "identity_filter": {"team": "T1"},
    }
    main_a = EntityTimeSeriesPropertyRef(
        **common,
        id=uuid.uuid4(),
        project_branch_id=None,
        property_name="points",
        value_column="points",
    )
    main_b = EntityTimeSeriesPropertyRef(
        **common,
        id=uuid.uuid4(),
        project_branch_id=None,
        property_name="rebounds",
        value_column="rebounds",
    )
    branch_a = EntityTimeSeriesPropertyRef(
        **common,
        id=uuid.uuid4(),
        project_branch_id=branch_id,
        property_name="points",
        value_column="new_points",
    )

    refs = _shadow_main_refs([main_a, main_b, branch_a], branch_id)

    assert refs == [main_b, branch_a]


def test_finalization_keeps_scope_and_drops_connection_local_stage() -> None:
    session = _Session()
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4())
    stage = TimeSeriesRefStage(scratch=_Scratch())

    finalize_time_series_property_ref_stage(
        session,
        mapping=mapping,
        datatable=SimpleNamespace(id=uuid.uuid4()),
        run=run,
        validation=_validation(2),
        tenant_id=uuid.uuid4(),
        stage=stage,
    )

    statements = [str(statement) for statement, _params in session.executed]
    cleanup = next(statement for statement in statements if statement.startswith("DELETE FROM"))
    assert cleanup.startswith("DELETE FROM entity_timeseries_source_refs")
    assert "target.mapping_id = :mapping_id" in cleanup
    assert "target.project_id = :project_id" in cleanup
    assert "target.tenant_id IS NOT DISTINCT FROM :tenant_id" in cleanup
    assert "target.project_branch_id IS NOT DISTINCT FROM :project_branch_id" in cleanup
    assert "tabular_materialization_run_entities" in cleanup
    assert statements[-1] == "DROP TABLE IF EXISTS _ts_ref_properties"


def test_sqlite_normalized_finalization_is_idempotent() -> None:
    """The development fallback must not duplicate definitions or buckets."""

    engine = create_engine("sqlite://")
    with Session(engine) as session:
        session.execute(
            text(
                "CREATE TABLE tabular_materialization_run_entities ("
                "run_id CHAR(32), generation CHAR(32), ordinal INTEGER, row_key TEXT, "
                "entity_id CHAR(32), contribution_id CHAR(32), identity_filter_key TEXT, "
                "identity_filter JSON, is_new BOOLEAN, compiled_existing BOOLEAN, "
                "changed BOOLEAN, property_purged BOOLEAN)"
            )
        )
        session.execute(
            text(
                "CREATE TABLE entity_timeseries_property_definitions ("
                "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
                "tenant_id CHAR(32), project_id CHAR(32), project_branch_id CHAR(32), "
                "mapping_id CHAR(32), definition_fingerprint TEXT, property_name TEXT, "
                "timestamp_column TEXT, value_column TEXT, value_type TEXT, shadow TEXT)"
            )
        )
        session.execute(
            text(
                "CREATE UNIQUE INDEX ts_definition_key ON "
                "entity_timeseries_property_definitions "
                "(mapping_id, project_branch_id, definition_fingerprint, property_name)"
            )
        )
        session.execute(
            text(
                "CREATE TABLE entity_timeseries_source_refs ("
                "id CHAR(32) PRIMARY KEY, created_at DATETIME, updated_at DATETIME, "
                "tenant_id CHAR(32), project_id CHAR(32), project_branch_id CHAR(32), "
                "entity_id CHAR(32), mapping_id CHAR(32), datatable_id CHAR(32), "
                "definition_fingerprint TEXT, identity_filter_key TEXT, identity_filter JSON)"
            )
        )
        session.execute(
            text(
                "CREATE UNIQUE INDEX ts_source_key ON entity_timeseries_source_refs "
                "(entity_id, mapping_id, project_branch_id, identity_filter_key)"
            )
        )
        entity_id, generation, run_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        mapping_id, project_id, datatable_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        session.execute(
            text(
                "INSERT INTO tabular_materialization_run_entities ("
                "run_id, generation, ordinal, row_key, entity_id, contribution_id, "
                "identity_filter_key, identity_filter) VALUES "
                "(:run_id, :generation, 0, :row_key, :entity_id, :contribution_id, "
                ":identity_filter_key, :identity_filter)"
            ),
            {
                "run_id": run_id.hex,
                "generation": generation.hex,
                "row_key": str(entity_id),
                "entity_id": entity_id.hex,
                "contribution_id": uuid.uuid4().hex,
                "identity_filter_key": "T1",
                "identity_filter": '{"team_id":"T1"}',
            },
        )
        mapping = SimpleNamespace(id=mapping_id, project_id=project_id)
        datatable = SimpleNamespace(id=datatable_id)
        run = SimpleNamespace(id=run_id)
        stage = TimeSeriesRefStage(scratch=SimpleNamespace(generation=generation))
        validation = _validation(1)
        finalize_sources_sqlite(
            session,
            mapping=mapping,
            datatable=datatable,
            run=run,
            tenant_id=None,
            validation=validation,
            stage=stage,
            definition_fingerprint="a" * 64,
        )
        session.commit()
        finalize_sources_sqlite(
            session,
            mapping=mapping,
            datatable=datatable,
            run=run,
            tenant_id=None,
            validation=validation,
            stage=stage,
            definition_fingerprint="a" * 64,
        )
        session.commit()

        assert (
            session.exec(text("SELECT count(*) FROM entity_timeseries_property_definitions")).one()[
                0
            ]
            == 1
        )
        assert (
            session.exec(text("SELECT count(*) FROM entity_timeseries_source_refs")).one()[0] == 1
        )


def test_property_stage_handles_all_properties_without_windowed_merges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copied: dict[str, list[dict[str, Any]]] = {}

    def fake_copy(_session: Any, **kwargs: Any) -> int:
        rows = list(kwargs["rows"])
        copied[kwargs["table_name"]] = rows
        return len(rows)

    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.time_series."
        "copy_insert_mapping_rows",
        fake_copy,
    )
    session = _Session()
    mapping = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4())
    datatable = SimpleNamespace(id=uuid.uuid4())
    run = SimpleNamespace(id=uuid.uuid4())
    validation = _validation(200)
    entities = [(uuid.uuid4(), {"team_id": str(index)}) for index in range(10_000)]
    stage = prepare_time_series_property_ref_stage(
        session,
        mapping=mapping,
        tenant_id=uuid.uuid4(),
        scratch=_Scratch(),
        validation=validation,
    )
    assert stage is not None

    write_time_series_property_refs_batch(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=validation,
        tenant_id=uuid.uuid4(),
        materialized_entities=entities,
        stage=stage,
    )

    assert len(copied["_ts_ref_properties"]) == 200
    assert not any(
        str(statement).startswith("INSERT INTO entity_timeseries_property_refs")
        for statement in session.executed
    )
