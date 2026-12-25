"""Query-count and bounded-cardinality contracts for time-series readers."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

import backend.modules.ontology.timeseries.service as service
import backend.modules.ontology.timeseries.track as track
import backend.modules.ontology.timeseries.track_support as track_support
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import QueryResult
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.modules.ontology.timeseries.observations import (
    list_direct_observation_points,
)

pytestmark = pytest.mark.unit

UTC = timezone.utc


class _EmptyResult(list):
    def all(self):
        return self

    def scalars(self):
        return self


class _Session:
    def __init__(self, datatable):
        self.datatable = datatable
        self.statements = []

    def get(self, model, identifier):
        return self.datatable

    def execute(self, statement):
        self.statements.append(statement)
        return _EmptyResult()

    def exec(self, statement):
        self.statements.append(statement)
        return SimpleNamespace(all=lambda: [])


def _datatable(project_id):
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project_id,
        archived_at=None,
        columns=[
            {"name": "observed_at", "type": "TIMESTAMP"},
            {"name": "entity_key", "type": "TEXT"},
            {"name": "value", "type": "DOUBLE"},
        ],
    )


def _ref(table, project_id, value_column="value", identity="a"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        datatable_id=table.id,
        project_id=project_id,
        entity_id=uuid.uuid4(),
        project_branch_id=None,
        tenant_id=None,
        property_name="speed",
        timestamp_column="observed_at",
        value_column=value_column,
        value_type="number",
        identity_filter_key=identity,
        identity_filter={"entity_key": identity},
        updated_at=datetime(2026, 1, 1),
    )


def test_merged_compatible_refs_use_one_bounded_query_and_keep_source_ties(monkeypatch):
    project_id = uuid.uuid4()
    table = _datatable(project_id)
    refs = [_ref(table, project_id, identity=str(index)) for index in range(3)]
    session = _Session(table)
    calls = []

    def query(_session, _table, sql, *, params, source_columns=None):
        calls.append((sql, params))
        return QueryResult(
            rows=[
                {"ts": datetime(2026, 1, 1), "value": 1.0, "source_idx": 0},
                {"ts": datetime(2026, 1, 1), "value": 2.0, "source_idx": 1},
                {"ts": datetime(2026, 1, 1), "value": 3.0, "source_idx": 2},
            ],
            columns=["ts", "value", "source_idx"],
        )

    monkeypatch.setattr(service, "query_datatable", query)
    points, truncated = service._read_ref_batch(
        session,
        refs=refs,
        start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 2, tzinfo=UTC),
        granularity="raw",
        limit=10,
    )

    assert len(calls) == 1
    assert calls[0][0].count("FROM dt") == 1
    assert "WITH source AS MATERIALIZED" in calls[0][0]
    assert calls[0][0].count("UNION ALL") == 2
    assert calls[0][0].count("LIMIT 11") == 4
    assert truncated is False
    assert [point["source_ref_id"] for point in points] == [str(ref.id) for ref in refs]


def test_merged_first_page_is_global_when_one_source_is_skewed(monkeypatch):
    project_id = uuid.uuid4()
    table = _datatable(project_id)
    refs = [_ref(table, project_id, identity=str(index)) for index in range(2)]
    session = _Session(table)
    captured = []

    def query(_session, _table, sql, *, params, source_columns=None):
        captured.append(sql)
        return QueryResult(
            rows=[
                {"ts": datetime(2026, 1, 1), "value": 1.0, "source_idx": 0},
                {"ts": datetime(2026, 1, 2), "value": 2.0, "source_idx": 0},
                {"ts": datetime(2026, 1, 3), "value": 3.0, "source_idx": 1},
            ],
            columns=["ts", "value", "source_idx"],
        )

    monkeypatch.setattr(service, "query_datatable", query)
    points, truncated = service._read_ref_batch(
        session,
        refs=refs,
        start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 4, tzinfo=UTC),
        granularity="raw",
        limit=2,
    )
    assert captured[0].count("LIMIT 3") == 3
    assert [point["timestamp"] for point in points] == [
        datetime(2026, 1, 1),
        datetime(2026, 1, 2),
        datetime(2026, 1, 3),
    ]
    assert truncated is True


def test_scalar_read_and_catalog_shadow_replaced_main_ref(monkeypatch):
    for module in (
        "backend.modules.ontology.timeseries.source_refs",
        "backend.modules.ontology.timeseries.service",
    ):
        monkeypatch.setattr(
            f"{module}.source_owners",
            lambda _session, **kw: {eid: {eid} for eid in kw["entity_ids"]},
        )
    project_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    table = _datatable(project_id)
    main_ref = _ref(table, project_id, identity="entity-41")
    main_ref.entity_id = entity_id
    branch_ref = _ref(table, project_id, identity="entity-41")
    branch_ref.entity_id = entity_id
    branch_ref.mapping_id = main_ref.mapping_id
    branch_ref.project_branch_id = branch_id
    refs = [main_ref, branch_ref]

    class _RefSession:
        def exec(self, statement):
            models = [item.get("entity") for item in statement.column_descriptions]
            if models and models[0].__name__ in {
                "EntityTimeSeriesSourceRef",
                "EntityTimeSeriesSourceRefCoverage",
            }:
                return SimpleNamespace(all=lambda: [])
            return SimpleNamespace(all=lambda: refs)

        def execute(self, _statement):
            return SimpleNamespace(all=lambda: [(ref.mapping_id,) for ref in refs])

    selected = []

    def read_single(_session, *, ref, **_kwargs):
        selected.append(ref)
        return SimpleNamespace(points=[], point_count=0)

    monkeypatch.setattr(service, "list_direct_observations", lambda *_a, **_k: [])
    monkeypatch.setattr(service, "_read_single_ref", read_single)
    entity = SimpleNamespace(id=entity_id, project_id=project_id)

    with selected_branch_scope(branch_id):
        summaries = service.list_entity_timeseries_refs(
            _RefSession(), entity_ids=[entity_id], project_id=project_id, tenant_id=None
        )
        service.read_entity_timeseries(
            _RefSession(),
            entity=entity,
            property_name="speed",
            tenant_id=None,
            start=datetime(2026, 1, 1, tzinfo=UTC),
            end=datetime(2026, 1, 2, tzinfo=UTC),
            granularity="raw",
            limit=10,
        )

    assert summaries[entity_id] == [branch_ref]
    assert selected == [branch_ref]


def test_batched_identity_predicates_do_not_prefix_replace_columns(monkeypatch):
    project_id = uuid.uuid4()
    table = _datatable(project_id)
    ref = _ref(table, project_id, identity="ignored")
    ref.identity_filter = {"id": "one", "id2": "two"}
    session = _Session(table)
    captured = []

    def query(_session, _table, sql, *, params, source_columns=None):
        captured.append((sql, params))
        return QueryResult(rows=[], columns=[])

    monkeypatch.setattr(service, "query_datatable", query)
    service._read_ref_batch(
        session,
        refs=[ref],
        start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 2, tzinfo=UTC),
        granularity="raw",
        limit=2,
    )
    sql, params = captured[0]
    assert "source_col_" in sql
    assert params[-2:] == ["one", "two"]
    assert "s.source_col_0 = ? AND s.source_col_1 = ?" in sql


def test_track_count_is_carried_by_the_bounded_read(monkeypatch):
    project_id = uuid.uuid4()
    table = _datatable(project_id)
    group = track._SourceGroup(
        mapping_id=uuid.uuid4(),
        datatable_id=table.id,
        identity_filter_key="a",
        identity_filter={"entity_key": "a"},
        timestamp_column="observed_at",
        lat_column="lat",
        lon_column="lon",
        path_column=None,
    )
    table.columns.extend([{"name": "lat", "type": "DOUBLE"}, {"name": "lon", "type": "DOUBLE"}])
    session = _Session(table)
    calls = []

    def run(_session, _table, sql, *, params, source_columns=None):
        calls.append(sql)
        return [
            {
                "ts": datetime(2026, 1, 1),
                "lat": 41.0,
                "lon": -87.0,
                "total_n": 1_000_000,
            }
        ]

    monkeypatch.setattr(track, "_run", run)
    _segment, total = track._read_group(
        session,
        group=group,
        start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 2, tzinfo=UTC),
        granularity="raw",
        result_limit=101,
    )

    assert len(calls) == 1
    assert "COUNT(*) OVER () AS total_n" in calls[0]
    assert "LIMIT 101" in calls[0]
    assert total == 1_000_000


def test_track_groups_same_datatable_identity_separately_per_mapping(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.ontology.timeseries.source_refs.source_owners",
        lambda _session, **kw: {eid: {eid} for eid in kw["entity_ids"]},
    )
    project_id = uuid.uuid4()
    entity_id = uuid.uuid4()
    table = _datatable(project_id)
    mapping_a = uuid.uuid4()
    mapping_b = uuid.uuid4()
    refs = []
    for mapping_id, lat_column, lon_column in (
        (mapping_a, "lat_a", "lon_a"),
        (mapping_b, "lat_b", "lon_b"),
    ):
        for property_name, value_column in (
            ("ping_lat", lat_column),
            ("ping_lon", lon_column),
        ):
            ref = _ref(table, project_id, value_column=value_column, identity="same")
            ref.entity_id = entity_id
            ref.mapping_id = mapping_id
            ref.property_name = property_name
            refs.append(ref)

    class _RefSession:
        def exec(self, statement):
            models = [item.get("entity") for item in statement.column_descriptions]
            if models and models[0].__name__ in {
                "EntityTimeSeriesSourceRef",
                "EntityTimeSeriesSourceRefCoverage",
            }:
                return SimpleNamespace(all=lambda: [])
            return SimpleNamespace(all=lambda: refs)

        def execute(self, _statement):
            return SimpleNamespace(all=lambda: [(ref.mapping_id,) for ref in refs])

    groups = track_support.build_source_groups(
        _RefSession(),  # type: ignore[arg-type]
        entity_id=entity_id,
        binding=SimpleNamespace(
            lat_property="ping_lat",
            lon_property="ping_lon",
            path_property=None,
        ),
        tenant_id=None,
        project_id=project_id,
    )

    assert {(group.mapping_id, group.lat_column, group.lon_column) for group in groups} == {
        (mapping_a, "lat_a", "lon_a"),
        (mapping_b, "lat_b", "lon_b"),
    }


def test_direct_bucket_is_database_expression_with_a_wire_cap(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.ontology.timeseries.observations.source_owners",
        lambda _session, **kw: {eid: {eid} for eid in kw["entity_ids"]},
    )
    session = _Session(None)
    list_direct_observation_points(
        session,
        entity_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        property_name="speed",
        start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 2, tzinfo=UTC),
        value_type="number",
        granularity="hour",
        limit=100,
    )
    sql = str(
        session.statements[0].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "date_trunc('hour'" in sql
    assert "avg(CAST(nullif(CAST(" in sql
    assert "LIMIT" in sql


def test_direct_bucket_executes_and_preserves_bucket_cardinality(db_session, project):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="vehicle",
        canonical_name="bucket fixture",
        properties={},
    )
    db_session.add(entity)
    db_session.flush()
    rows = [
        EntityTimeSeriesObservation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            property_name="speed",
            observed_at=datetime(2026, 1, 1, 10, 5, tzinfo=UTC),
            value=10.0,
            value_type="number",
            deduplication_key=uuid.uuid4().hex,
            evidence="fixture",
        ),
        EntityTimeSeriesObservation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            property_name="speed",
            observed_at=datetime(2026, 1, 1, 10, 35, tzinfo=UTC),
            value=20.0,
            value_type="number",
            deduplication_key=uuid.uuid4().hex,
            evidence="fixture",
        ),
        EntityTimeSeriesObservation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            property_name="speed",
            observed_at=datetime(2026, 1, 1, 11, 5, tzinfo=UTC),
            value=30.0,
            value_type="number",
            deduplication_key=uuid.uuid4().hex,
            evidence="fixture",
        ),
    ]
    db_session.add_all(rows)
    db_session.add_all(
        [
            EntityTimeSeriesObservation(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                property_name="state",
                observed_at=datetime(2026, 1, 1, 10, 5, tzinfo=UTC),
                value="idle",
                value_type="string",
                deduplication_key=uuid.uuid4().hex,
                evidence="fixture",
            ),
            EntityTimeSeriesObservation(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                property_name="state",
                observed_at=datetime(2026, 1, 1, 10, 35, tzinfo=UTC),
                value="moving",
                value_type="string",
                deduplication_key=uuid.uuid4().hex,
                evidence="fixture",
            ),
        ]
    )
    db_session.commit()

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        points = list_direct_observation_points(
            db_session,
            entity_id=entity.id,
            tenant_id=project.tenant_id,
            property_name="speed",
            start=datetime(2026, 1, 1, tzinfo=UTC),
            end=datetime(2026, 1, 2, tzinfo=UTC),
            value_type="number",
            granularity="hour",
            limit=10,
        )
    assert len(points) == 2
    assert [point["value"] for point in points] == [15.0, 30.0]
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        state_points = list_direct_observation_points(
            db_session,
            entity_id=entity.id,
            tenant_id=project.tenant_id,
            property_name="state",
            start=datetime(2026, 1, 1, tzinfo=UTC),
            end=datetime(2026, 1, 2, tzinfo=UTC),
            value_type="string",
            granularity="hour",
            limit=10,
        )
    assert [point["value"] for point in state_points] == ["moving"]
