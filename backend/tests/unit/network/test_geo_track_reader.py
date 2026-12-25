"""Tracks: the ways a drawn path can lie, and the checks that stop each one.

Every test here corresponds to a specific wrong picture on a map:

- lat and lon taken from different observations -> a vessel in a Kansas field;
- two merged sources interleaved on the time axis -> a saw-tooth teleport;
- a 0,0 signal-loss fix drawn -> a line to the Gulf of Guinea;
- a path truncated at a budget -> an asset that appears to have stopped;
- a branch's re-materialized refs read alongside Main's -> every leg doubled;
- geometry Lodge invented drawn as if the source supplied it.

The DuckDB layer is monkeypatched rather than exercised: what is under test is
the SQL this module emits and the shapes it assembles, and a real engine would
test DuckDB.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlmodel import Session, select

import backend.modules.ontology.timeseries.track as track_mod
from backend.core.io.postgres_copy import copy_insert_values
from backend.core.tables.duckdb import QueryResult
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    GEO_TRACK_PROVENANCE_SUPPLIED,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.entity_types.validation import (
    InvalidPropertyError,
    validate_geo_track_binding,
)
from backend.modules.ontology.geo.track_bindings import (
    GeoTrackBinding,
    geo_track_binding_from_config,
)
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError
from backend.modules.ontology.timeseries.track import (
    GEO_TRACK_POINT_BUDGET,
    read_entity_track,
)

pytestmark = pytest.mark.unit

UTC = timezone.utc

_TRACK_PROPERTIES = [
    {"name": "ping_lat", "type": "number"},
    {"name": "ping_lon", "type": "number"},
    {"name": "leg_path", "type": "geometry"},
]

_BINDING = GeoTrackBinding(
    kind="lat_lon_series",
    lat_property="ping_lat",
    lon_property="ping_lon",
)

_BINDING_WITH_PATH = GeoTrackBinding(
    kind="lat_lon_series",
    lat_property="ping_lat",
    lon_property="ping_lon",
    path_property="leg_path",
)

WINDOW_START = datetime(2026, 1, 1, tzinfo=UTC)
WINDOW_END = datetime(2026, 1, 2, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Binding shape
# ---------------------------------------------------------------------------


def test_track_binding_accepts_the_declared_shape() -> None:
    validate_geo_track_binding({}, properties=_TRACK_PROPERTIES)
    validate_geo_track_binding(
        {
            "kind": "lat_lon_series",
            "lat_property": "ping_lat",
            "lon_property": "ping_lon",
            "path_property": "leg_path",
            "srid": 4326,
        },
        properties=_TRACK_PROPERTIES,
    )


@pytest.mark.parametrize(
    "config,fragment",
    [
        ({"kind": "gps"}, "kind"),
        (
            {
                "kind": "lat_lon_series",
                "lat_property": "ping_lat",
                "lon_property": "ping_lon",
                "lat_column": "ping_lat",
            },
            "unknown key",
        ),
        (
            {
                "kind": "lat_lon_series",
                "lat_property": "ping_lat",
                "lon_property": "ping_lon",
                "srid": 3857,
            },
            "srid",
        ),
        (
            {
                "kind": "lat_lon_series",
                "lat_property": "ping_lat",
                "lon_property": "ping_lat",
            },
            "different properties",
        ),
        (
            {
                "kind": "lat_lon_series",
                "lat_property": "ping_lat",
                "lon_property": "absent",
            },
            "not a declared property",
        ),
        (
            {
                "kind": "lat_lon_series",
                "lat_property": "ping_lat",
                "lon_property": "ping_lon",
                "path_property": "ping_lat",
            },
            "requires type 'geometry'",
        ),
    ],
)
def test_track_binding_rejects_shapes_that_would_fail_silently(
    config: dict[str, Any], fragment: str
) -> None:
    """Each of these persists happily and then yields an empty or wrong track."""

    with pytest.raises(InvalidPropertyError) as excinfo:
        validate_geo_track_binding(config, properties=_TRACK_PROPERTIES)
    assert fragment in str(excinfo.value)


def test_path_property_must_be_declared_geometry() -> None:
    """A LINESTRING declared 'string' is structurally unqueryable, not a path."""

    with pytest.raises(InvalidPropertyError) as excinfo:
        validate_geo_track_binding(
            {
                "kind": "lat_lon_series",
                "lat_property": "ping_lat",
                "lon_property": "ping_lon",
                "path_property": "leg_path",
            },
            properties=[
                {"name": "ping_lat", "type": "number"},
                {"name": "ping_lon", "type": "number"},
                {"name": "leg_path", "type": "string"},
            ],
        )
    assert "geometry" in str(excinfo.value)


def test_binding_parser_refuses_both_axes_on_one_column() -> None:
    """Stored rows are parsed tolerantly, but not into a 45-degree diagonal."""

    assert (
        geo_track_binding_from_config(
            {
                "kind": "lat_lon_series",
                "lat_property": "ping_lat",
                "lon_property": "ping_lat",
            }
        )
        is None
    )
    assert geo_track_binding_from_config({}) is None
    assert geo_track_binding_from_config({"kind": "nonsense"}) is None
    parsed = geo_track_binding_from_config(
        {
            "kind": "lat_lon_series",
            "lat_property": "ping_lat",
            "lon_property": "ping_lon",
            "srid": 4326,
        }
    )
    assert parsed == _BINDING


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "lat,lon",
    [
        (None, 10.0),
        (10.0, None),
        ("north", 10.0),
        (91.0, 10.0),
        (-90.5, 10.0),
        (10.0, 181.0),
        (float("nan"), 10.0),
        (10.0, float("inf")),
    ],
)
def test_positions_off_the_earth_are_refused(lat: Any, lon: Any) -> None:
    assert track_mod._coerce_position(lat, lon) is None


def test_zero_zero_is_in_range_and_is_not_this_check() -> None:
    """0,0 is a real coordinate. The signal-loss case is a data problem, not a
    range problem, and pretending otherwise would silently drop a legitimate
    Gulf-of-Guinea fix."""

    assert track_mod._coerce_position(0.0, 0.0) == (0.0, 0.0)


def test_supplied_path_accepts_only_linear_geometry() -> None:
    stamp = datetime(2026, 1, 1, 12, tzinfo=UTC)
    path = track_mod._supplied_path("LINESTRING (10 20, 11 21, 12 22)", timestamp=stamp)
    assert path is not None
    assert path.provenance == GEO_TRACK_PROVENANCE_SUPPLIED
    assert path.coordinates == [(10.0, 20.0), (11.0, 21.0), (12.0, 22.0)]

    # A point is not a route, and neither is a polygon. Coercing one into a
    # drawn line would put geometry on the map the source never asserted.
    assert track_mod._supplied_path("POINT (10 20)", timestamp=stamp) is None
    assert track_mod._supplied_path("POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))", timestamp=stamp) is None
    assert track_mod._supplied_path("not geometry at all", timestamp=stamp) is None
    assert track_mod._supplied_path(None, timestamp=stamp) is None
    # One vertex cannot be drawn as a path.
    assert track_mod._supplied_path("LINESTRING (10 20)", timestamp=stamp) is None


def test_supplied_path_off_the_earth_is_refused() -> None:
    stamp = datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert track_mod._supplied_path("LINESTRING (10 20, 400 21)", timestamp=stamp) is None


def test_granularity_for_span_coarsens_only_as_far_as_the_window_needs() -> None:
    # The map's window comes from the data's valid time, and a person's
    # location history can start decades back. That window must be answered,
    # at the finest bucket whose scan cap fits, never refused.
    assert track_mod.granularity_for_span("raw", timedelta(days=366)) == "raw"
    assert track_mod.granularity_for_span("raw", timedelta(days=365 * 10)) == "raw"
    assert track_mod.granularity_for_span("raw", timedelta(days=365 * 17)) == "day"
    assert track_mod.granularity_for_span("raw", timedelta(days=365 * 60)) == "month"
    # Never finer than what was asked for.
    assert track_mod.granularity_for_span("hour", timedelta(days=30)) == "hour"
    assert track_mod.granularity_for_span("month", timedelta(days=30)) == "month"
    with pytest.raises(TimeSeriesReadError) as exc_info:
        track_mod.granularity_for_span("raw", timedelta(days=365 * 201))
    assert exc_info.value.kind == "bad_request"


def test_suggested_granularity_is_a_guarantee_not_a_guess() -> None:
    """The suggestion must be a granularity that will actually fit.

    A refusal that suggests a granularity which also refuses is a refusal the
    operator cannot act on.
    """

    span = timedelta(days=30)
    suggested = track_mod._suggested_granularity(
        granularity="raw",
        span=span,
        group_count=1,
        point_budget=1_000,
    )
    assert suggested == "hour"  # 30 days of hours is 720, under 1000
    # The ladder only ever moves coarser than what was asked for.
    assert (
        track_mod._suggested_granularity(
            granularity="day",
            span=span,
            group_count=1,
            point_budget=1_000,
        )
        == "month"
    )
    # Nothing coarser than year exists.
    assert (
        track_mod._suggested_granularity(
            granularity="year",
            span=span,
            group_count=1,
            point_budget=1,
        )
        is None
    )
    # Source groups multiply the bound: five vessels' worth of hourly buckets
    # over 30 days is 3600, so hour no longer fits and the ladder moves on.
    assert (
        track_mod._suggested_granularity(
            granularity="raw",
            span=span,
            group_count=5,
            point_budget=1_000,
        )
        == "day"
    )
    # Native validity states cannot be bucketed away. They remain part of the
    # guarantee at every suggested DataTable granularity.
    assert (
        track_mod._suggested_granularity(
            granularity="raw",
            span=span,
            group_count=1,
            fixed_points=900,
            point_budget=1_000,
        )
        == "day"
    )
    assert (
        track_mod._suggested_granularity(
            granularity="raw",
            span=span,
            group_count=0,
            fixed_points=1_001,
            point_budget=1_000,
        )
        is None
    )


# ---------------------------------------------------------------------------
# Fixtures for the reader
# ---------------------------------------------------------------------------


def _telematics_table(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Fleet Pings",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[
            {"name": "unit_id", "type": "TEXT"},
            {"name": "observed_at", "type": "TIMESTAMP"},
            {"name": "lat", "type": "DOUBLE"},
            {"name": "lon", "type": "DOUBLE"},
            {"name": "leg_wkt", "type": "GEOMETRY"},
        ],
    )
    session.add(table)
    session.commit()
    return table


def _truck(session: Session, project: Project) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="truck",
        canonical_name="Unit 41",
        properties={},
    )
    session.add(entity)
    session.commit()
    return entity


def _add_refs(
    session: Session,
    *,
    project: Project,
    entity: Entity,
    table: DataTable,
    identity: dict[str, Any],
    version: int = 1,
    with_path: bool = False,
    project_branch_id: uuid.UUID | None = None,
) -> None:
    """One source record's refs: lat, lon, and optionally supplied path."""

    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=version,
        status="active",
        name=f"pings {identity}",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "truck", "aggregation": "time_series"},
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="completed",
    )
    session.add(run)
    session.flush()
    columns = [("ping_lat", "lat", "number"), ("ping_lon", "lon", "number")]
    if with_path:
        columns.append(("leg_path", "leg_wkt", "string"))
    identity_key = ",".join(f"{k}={v}" for k, v in sorted(identity.items()))
    for property_name, value_column, value_type in columns:
        session.add(
            EntityTimeSeriesPropertyRef(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=project_branch_id,
                entity_id=entity.id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                datatable_id=table.id,
                property_name=property_name,
                timestamp_column="observed_at",
                value_column=value_column,
                value_type=value_type,
                identity_filter=identity,
                identity_filter_key=identity_key,
            )
        )
    session.commit()


class _Recorder:
    """Stand-in for ``query_datatable`` that records every statement issued."""

    def __init__(self, *, count: int, rows: list[dict[str, Any]] | None = None) -> None:
        self.count = count
        self.rows = rows or []
        self.statements: list[str] = []
        self.params: list[Any] = []
        self.projections: list[list[str] | None] = []

    def __call__(
        self,
        session: Session,
        datatable: DataTable,
        sql: str,
        *,
        params: Any = None,
        transaction_id: Any = None,
        source_columns: list[str] | None = None,
    ) -> QueryResult:
        self.statements.append(sql)
        self.params.append(params)
        self.projections.append(source_columns)
        if " AS n " in f" {sql} " or sql.strip().startswith("SELECT COUNT"):
            return QueryResult(rows=[{"n": self.count}], columns=["n"])
        rows = [dict(row, total_n=self.count) for row in self.rows]
        if not rows:
            rows = [{"ts": None, "lat": None, "lon": None, "total_n": self.count}]
        return QueryResult(rows=rows, columns=["ts", "lat", "lon", "total_n"])

    @property
    def data_statements(self) -> list[str]:
        return [sql for sql in self.statements if " AS n" not in sql]


def _read(
    session: Session,
    *,
    project: Project,
    entity: Entity,
    binding: GeoTrackBinding = _BINDING,
    granularity: str = "raw",
    point_budget: int = GEO_TRACK_POINT_BUDGET,
) -> Any:
    return read_entity_track(
        session,
        entity_id=entity.id,
        entity_type=entity.entity_type,
        binding=binding,
        tenant_id=project.tenant_id,
        project_id=project.id,
        start=WINDOW_START,
        end=WINDOW_END,
        granularity=granularity,  # type: ignore[arg-type]
        point_budget=point_budget,
    )


# ---------------------------------------------------------------------------
# The reader
# ---------------------------------------------------------------------------


def test_lat_and_lon_come_from_one_query_over_one_row(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bug this exists to prevent: a coordinate assembled from two reads.

    Two independent reads at the same granularity can bucket differently when
    one column has a null, and the result is a position the asset never
    occupied. So there is exactly ONE data statement and it projects both axes.
    """

    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(db_session, project=project, entity=entity, table=table, identity={"unit_id": "41"})
    recorder = _Recorder(
        count=2,
        rows=[
            {"ts": datetime(2026, 1, 1, 1, tzinfo=UTC), "lat": 43.07, "lon": -89.4},
            {"ts": datetime(2026, 1, 1, 2, tzinfo=UTC), "lat": 43.08, "lon": -89.5},
        ],
    )
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    track = _read(db_session, project=project, entity=entity)

    assert len(recorder.data_statements) == 1
    statement = recorder.data_statements[0]
    assert "AS lat" in statement and "AS lon" in statement
    assert track.status == "ok"
    assert [(point.lat, point.lon) for point in track.segments[0].points] == [
        (43.07, -89.4),
        (43.08, -89.5),
    ]


def test_coarsening_uses_arg_max_on_one_timestamp_and_never_averages(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Averaging two positions produces a point the asset never occupied."""

    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(db_session, project=project, entity=entity, table=table, identity={"unit_id": "41"})
    recorder = _Recorder(count=1, rows=[])
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    _read(db_session, project=project, entity=entity, granularity="hour")

    statement = recorder.data_statements[0]
    assert "AVG(" not in statement.upper()
    assert statement.count("arg_max(") == 2
    # Both arg_max calls are keyed on the identical timestamp expression, which
    # is what makes the coarsened pair one real observation.
    assert "arg_max(dt.lat, dt.observed_at)" in statement
    assert "arg_max(dt.lon, dt.observed_at)" in statement


def test_two_source_records_are_two_segments_never_interleaved(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A merged entity is two vessels' breadcrumbs, not one saw-tooth path.

    ``service._read_merged_series`` interleaves on the time axis, which is right
    for a scalar and catastrophic for a path: it draws a line teleporting
    between two assets. Tracks union by SEGMENT instead.
    """

    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(db_session, project=project, entity=entity, table=table, identity={"unit_id": "41"})
    _add_refs(
        db_session,
        project=project,
        entity=entity,
        table=table,
        identity={"unit_id": "42"},
        version=2,
    )
    recorder = _Recorder(
        count=1,
        rows=[{"ts": datetime(2026, 1, 1, 1, tzinfo=UTC), "lat": 43.0, "lon": -89.0}],
    )
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    track = _read(db_session, project=project, entity=entity)

    assert len(track.segments) == 2
    assert {segment.identity_filter_key for segment in track.segments} == {
        "unit_id=41",
        "unit_id=42",
    }
    assert all(len(segment.points) == 1 for segment in track.segments)


def test_duckdb_naive_track_timestamp_is_restored_as_utc(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(db_session, project=project, entity=entity, table=table, identity={"unit_id": "41"})
    observed_at = datetime(2026, 1, 1, 14, 30)
    recorder = _Recorder(
        count=1,
        rows=[{"ts": observed_at, "lat": 43.0, "lon": -89.0}],
    )
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    result = _read(db_session, project=project, entity=entity)

    assert result.segments[0].points[0].timestamp == observed_at.replace(tzinfo=UTC)


def test_a_group_missing_one_axis_is_dropped_whole(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Half a coordinate is not a position, so the group is not half-read."""

    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(db_session, project=project, entity=entity, table=table, identity={"unit_id": "41"})
    # Strip the longitude ref, leaving a group that can only answer latitude.
    for ref in db_session.exec(select(EntityTimeSeriesPropertyRef)).all():
        if ref.property_name == "ping_lon":
            db_session.delete(ref)
    db_session.commit()
    recorder = _Recorder(count=1, rows=[])
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    track = _read(db_session, project=project, entity=entity)

    assert track.status == "no_observations"
    assert track.segments == []
    assert recorder.statements == []


def test_over_budget_returns_zero_segments_and_the_real_count(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A path cut at a budget is a claim the asset stopped moving.

    Asserted as ``segments == []``, deliberately -- a prefix of the right length
    would satisfy a length assertion and still be the lie.
    """

    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(db_session, project=project, entity=entity, table=table, identity={"unit_id": "41"})
    recorder = _Recorder(count=250_000, rows=[])
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    track = _read(db_session, project=project, entity=entity, point_budget=1_000)

    assert track.status == "over_budget"
    assert track.segments == []
    assert track.point_count == 250_000
    assert track.suggested_granularity is not None
    # The bounded read carries the exact count; it does not run a second scan.
    assert len(recorder.data_statements) == 1


def test_out_of_range_fixes_are_dropped_per_point_and_counted(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One bad fix must not lose the journey, and must not be invisible."""

    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(db_session, project=project, entity=entity, table=table, identity={"unit_id": "41"})
    recorder = _Recorder(
        count=3,
        rows=[
            {"ts": datetime(2026, 1, 1, 1, tzinfo=UTC), "lat": 43.0, "lon": -89.0},
            {"ts": datetime(2026, 1, 1, 2, tzinfo=UTC), "lat": 999.0, "lon": -89.0},
            {"ts": datetime(2026, 1, 1, 3, tzinfo=UTC), "lat": 43.2, "lon": -89.2},
        ],
    )
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    track = _read(db_session, project=project, entity=entity)

    segment = track.segments[0]
    assert len(segment.points) == 2
    assert segment.out_of_range_points == 1
    assert track.point_count == 2


def test_supplied_geometry_is_returned_beside_the_pings_not_instead_of_them(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The source's road polyline is drawn as ``supplied``; the pings remain.

    Keeping both is what lets the pane label them differently. Merging them into
    one polyline would produce a line that is partly measured and partly given,
    with no way to tell which part is which.
    """

    table = _telematics_table(db_session, project)
    entity = _truck(db_session, project)
    _add_refs(
        db_session,
        project=project,
        entity=entity,
        table=table,
        identity={"unit_id": "41"},
        with_path=True,
    )
    recorder = _Recorder(
        count=2,
        rows=[
            {
                "ts": datetime(2026, 1, 1, 1, tzinfo=UTC),
                "lat": 43.0,
                "lon": -89.0,
                "path": "LINESTRING (-89.0 43.0, -89.05 43.02, -89.1 43.05)",
            },
            {
                "ts": datetime(2026, 1, 1, 2, tzinfo=UTC),
                "lat": 43.05,
                "lon": -89.1,
                "path": None,
            },
        ],
    )
    monkeypatch.setattr(track_mod, "query_datatable", recorder)

    track = _read(db_session, project=project, entity=entity, binding=_BINDING_WITH_PATH)

    segment = track.segments[0]
    assert "AS path" in recorder.data_statements[0]
    assert len(segment.points) == 2
    assert len(segment.paths) == 1
    assert segment.paths[0].provenance == GEO_TRACK_PROVENANCE_SUPPLIED
    assert segment.paths[0].coordinates[0] == (-89.0, 43.0)


def test_an_unbound_type_reports_that_it_does_not_move(
    db_session: Session,
    project: Project,
) -> None:
    entity = _truck(db_session, project)
    track = _read(db_session, project=project, entity=entity, binding=None)  # type: ignore[arg-type]
    assert track.status == "no_binding"
    assert track.segments == []


# ---------------------------------------------------------------------------
# The migration trap
# ---------------------------------------------------------------------------


def test_copy_writer_omitting_geo_track_binding_still_inserts(
    db_session: Session,
    project: Project,
) -> None:
    """The trap this repo has hit before.

    ``copy_insert_values`` only writes the columns present in the value dicts.
    A NOT NULL column whose default lives only in the ORM therefore fails the
    COPY with a NotNullViolation, and every bulk type writer breaks. The
    server_default has to be on the DB column, which is what this proves.
    """

    now = datetime.now(tz=UTC)
    row_id = uuid.uuid4()
    copy_insert_values(
        db_session,
        table=EntityTypeDefinition.__table__,
        values=[
            {
                "id": row_id,
                "created_at": now,
                "updated_at": now,
                "tenant_id": project.tenant_id,
                "project_id": project.id,
                "name": "vessel",
                "display_name": "Vessel",
                "stratum": "world",
                "properties": [],
                "operational_config": {},
                "geo_binding": {},
                "type_aliases": [],
            }
        ],
    )
    db_session.commit()

    written = db_session.get(EntityTypeDefinition, row_id)
    assert written is not None
    assert written.geo_track_binding == {}
