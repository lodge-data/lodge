"""Time-series properties reach the agent, and season-year columns read.

Before this, ``EntityTimeSeriesPropertyRef`` had zero consumers outside one
admin endpoint: the agent could neither discover that a property was a
timeline nor read its values, and a bare-year ``season`` timestamp column
(the shape of every per-season stat table) failed at read time because
``time_bucket`` needs a real instant.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

import pytest
from sqlmodel import Session

import backend.modules.ontology.timeseries.service as service_mod
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.tables.duckdb import QueryResult
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.timeseries.service import (
    TimeSeriesReadError,
    read_entity_timeseries,
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]

UTC = timezone.utc


def _season_table(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Team Season Stats",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[
            {"name": "team_id", "type": "TEXT"},
            {"name": "season", "type": "BIGINT"},
            {"name": "adj_em", "type": "NUMERIC"},
        ],
    )
    session.add(table)
    session.commit()
    return table


def _entity_with_ref(
    session: Session, project: Project, table: DataTable
) -> tuple[Entity, EntityTimeSeriesPropertyRef]:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Duke",
        properties={},
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="season stats",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "team", "aggregation": "time_series"},
    )
    session.add_all([entity, mapping])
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
    ref = EntityTimeSeriesPropertyRef(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_id=entity.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        datatable_id=table.id,
        property_name="adj_em",
        timestamp_column="season",
        value_column="adj_em",
        value_type="number",
        identity_filter={"team_id": "duke"},
    )
    session.add(ref)
    session.commit()
    return entity, ref


def _fake_points(captured: dict[str, Any]):
    def fake_query(
        session, datatable, sql, *, params=None, transaction_id=None, source_columns=None
    ):
        captured["sql"] = sql
        captured["params"] = params
        captured["source_columns"] = source_columns
        return QueryResult(
            rows=[
                {"ts": datetime(2023, 7, 1, tzinfo=UTC), "value": 24.1},
                {"ts": datetime(2024, 7, 1, tzinfo=UTC), "value": 18.9},
            ],
            columns=["ts", "value"],
        )

    return fake_query


def test_bare_year_timestamp_column_expands_at_read_time(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _season_table(db_session, project)
    entity, _ref = _entity_with_ref(db_session, project, table)
    captured: dict[str, Any] = {}
    monkeypatch.setattr(service_mod, "query_datatable", _fake_points(captured))

    read = read_entity_timeseries(
        db_session,
        entity=entity,
        property_name="adj_em",
        tenant_id=project.tenant_id,
        start=datetime(2000, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 1, tzinfo=UTC),
        granularity="year",
        limit=100,
    )

    # A BIGINT season column cannot be compared as an instant: the SQL must
    # expand plausible years via make_timestamp (mid-year, per
    # year_probe_instant) while still accepting ISO text dates via TRY_CAST.
    assert "TRY_CAST(dt.season AS TIMESTAMP)" in captured["sql"]
    assert "make_timestamp(TRY_CAST(dt.season AS INTEGER), 7, 1, 0, 0, 0)" in captured["sql"]
    assert "BETWEEN 1000 AND 9999" in captured["sql"]
    assert "INTERVAL 1 YEAR" in captured["sql"]
    assert read.point_count == 2
    # Identity filter scopes the read to this entity's rows.
    assert "duke" in captured["params"]


def test_real_timestamp_columns_are_used_directly(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _season_table(db_session, project)
    table.columns = [
        {"name": "team_id", "type": "TEXT"},
        {"name": "season", "type": "TIMESTAMP"},
        {"name": "adj_em", "type": "NUMERIC"},
    ]
    db_session.add(table)
    entity, _ref = _entity_with_ref(db_session, project, table)
    captured: dict[str, Any] = {}
    monkeypatch.setattr(service_mod, "query_datatable", _fake_points(captured))

    read_entity_timeseries(
        db_session,
        entity=entity,
        property_name="adj_em",
        tenant_id=project.tenant_id,
        start=datetime(2020, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 1, tzinfo=UTC),
        granularity="raw",
        limit=100,
    )
    assert "make_timestamp" not in captured["sql"]
    assert "dt.season" in captured["sql"]


def test_span_caps_scale_with_granularity(
    db_session: Session,
    project: Project,
) -> None:
    table = _season_table(db_session, project)
    entity, _ref = _entity_with_ref(db_session, project, table)

    # 24 years of seasons: fine at year granularity...
    long_start = datetime(2000, 1, 1, tzinfo=UTC)
    long_end = datetime(2024, 1, 1, tzinfo=UTC)
    with pytest.raises(TimeSeriesReadError) as excinfo:
        # ...but rejected raw, where the row cost is unbounded.
        read_entity_timeseries(
            db_session,
            entity=entity,
            property_name="adj_em",
            tenant_id=project.tenant_id,
            start=long_start,
            end=long_end,
            granularity="raw",
            limit=100,
        )
    assert excinfo.value.kind == "bad_request"


@pytest.mark.asyncio
async def test_agent_discovers_and_reads_series(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = _season_table(db_session, project)
    entity, _ref = _entity_with_ref(db_session, project, table)
    captured: dict[str, Any] = {}
    monkeypatch.setattr(service_mod, "query_datatable", _fake_points(captured))

    @contextmanager
    def factory() -> Iterator[Session]:
        yield db_session

    tool = QueryOntologyTool(factory, project.id, user_id=admin_user.id)

    # Discovery: the agent can see that adj_em is a timeline, not a scalar.
    listed = await tool.execute({"name_query": "Duke", "include_timeseries": True})
    ts_props = listed["entities"][0]["timeseries_properties"]
    assert [p["property"] for p in ts_props] == ["adj_em"]
    assert ts_props[0]["value_type"] == "number"

    # Read: one entity, one property, a timeline of values.
    result = await tool.execute(
        {
            "name_query": "Duke",
            "timeseries_property": "adj_em",
            "timeseries_granularity": "year",
        }
    )
    series = result["entities"][0]["timeseries"]
    assert series["point_count"] == 2
    assert series["points"][0]["value"] == 24.1
    assert series["truncated"] is False


@pytest.mark.asyncio
async def test_agent_series_read_errors_are_structured_not_raised(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    table = _season_table(db_session, project)
    _entity_with_ref(db_session, project, table)

    @contextmanager
    def factory() -> Iterator[Session]:
        yield db_session

    tool = QueryOntologyTool(factory, project.id, user_id=admin_user.id)
    result = await tool.execute({"name_query": "Duke", "timeseries_property": "no_such_property"})
    series = result["entities"][0]["timeseries"]
    assert series["kind"] == "not_found"
    assert "no_such_property" in series["error"]


def test_text_iso_date_columns_still_read_after_year_support(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TEXT columns holding ISO dates worked before year support (DuckDB's
    implicit VARCHAR cast) and must keep working: the expression tries a
    TIMESTAMP cast first and only falls back to year expansion."""
    table = _season_table(db_session, project)
    table.columns = [
        {"name": "team_id", "type": "TEXT"},
        {"name": "season", "type": "TEXT"},
        {"name": "adj_em", "type": "NUMERIC"},
    ]
    db_session.add(table)
    entity, _ref = _entity_with_ref(db_session, project, table)
    captured: dict[str, Any] = {}
    monkeypatch.setattr(service_mod, "query_datatable", _fake_points(captured))

    read_entity_timeseries(
        db_session,
        entity=entity,
        property_name="adj_em",
        tenant_id=project.tenant_id,
        start=datetime(2020, 1, 1, tzinfo=UTC),
        end=datetime(2026, 1, 1, tzinfo=UTC),
        granularity="year",
        limit=100,
    )
    assert "COALESCE(TRY_CAST(dt.season AS TIMESTAMP)" in captured["sql"]


def test_ref_pointing_outside_the_project_is_refused(
    db_session: Session,
    project: Project,
) -> None:
    """The ref is the trust link between entity and table; a ref that points
    at another project's table must never become a cross-project read."""
    import uuid as _uuid

    from backend.models.projects.projects import Project as ProjectModel

    table = _season_table(db_session, project)
    entity, ref = _entity_with_ref(db_session, project, table)
    other = ProjectModel(
        id=_uuid.uuid4(), tenant_id=project.tenant_id, name="other", owner_id=project.owner_id
    )
    db_session.add(other)
    db_session.flush()
    table.project_id = other.id
    db_session.add(table)
    db_session.commit()

    with pytest.raises(TimeSeriesReadError) as excinfo:
        read_entity_timeseries(
            db_session,
            entity=entity,
            property_name="adj_em",
            tenant_id=project.tenant_id,
            start=datetime(2020, 1, 1, tzinfo=UTC),
            end=datetime(2026, 1, 1, tzinfo=UTC),
            granularity="year",
            limit=100,
        )
    assert excinfo.value.kind == "gone"
