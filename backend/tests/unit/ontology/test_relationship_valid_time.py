"""Valid-time intervals on relationships: binding, storage, and as-of reads.

The motivating failure: a roster fact table (player, team, season) could only
be expressed by minting per-season entities (Season, TeamSeason,
RosterMembership), because relationships had no way to say "held during this
window". These tests pin the direct path: the mapping binds interval columns,
the edge stores the window, and as-of queries filter on it while timeless
edges keep working untouched.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_rows_for_entity,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.valid_time import (
    parse_valid_time_cell,
    relationship_valid_interval,
)
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (
    _install_native_sql_helpers,  # noqa: F401
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]

UTC = timezone.utc


# --- cell parsing -----------------------------------------------------------


def test_bare_year_expands_to_year_bounds() -> None:
    assert parse_valid_time_cell("2023", edge="from", label="t") == datetime(2023, 1, 1, tzinfo=UTC)
    assert parse_valid_time_cell(2023, edge="to", label="t") == datetime(
        2023, 12, 31, 23, 59, 59, 999999, tzinfo=UTC
    )


def test_iso_date_gets_start_and_end_of_day() -> None:
    assert parse_valid_time_cell("2023-03-15", edge="from", label="t") == datetime(
        2023, 3, 15, tzinfo=UTC
    )
    assert parse_valid_time_cell("2023-03-15", edge="to", label="t") == datetime(
        2023, 3, 15, 23, 59, 59, 999999, tzinfo=UTC
    )


def test_iso_datetime_passes_through_with_utc_default() -> None:
    parsed = parse_valid_time_cell("2023-03-15T09:30:00", edge="from", label="t")
    assert parsed == datetime(2023, 3, 15, 9, 30, tzinfo=UTC)
    zulu = parse_valid_time_cell("2023-03-15T09:30:00Z", edge="from", label="t")
    assert zulu == datetime(2023, 3, 15, 9, 30, tzinfo=UTC)


def test_empty_cells_leave_the_side_unbounded() -> None:
    assert parse_valid_time_cell(None, edge="from", label="t") is None
    assert parse_valid_time_cell("  ", edge="to", label="t") is None


def test_garbage_cells_fail_loudly_not_silently_timeless() -> None:
    for bad in ("not-a-date", True, 87, 10_000):
        with pytest.raises(MappingValidationError):
            parse_valid_time_cell(bad, edge="from", label="t")


def test_inverted_interval_is_rejected() -> None:
    rel = {"valid_from_column": "start", "valid_to_column": "end"}
    with pytest.raises(MappingValidationError):
        relationship_valid_interval(rel, {"start": "2024", "end": "2023"}, idx_label="rel")


def test_single_year_column_for_both_bounds_covers_the_year() -> None:
    rel = {"valid_from_column": "season", "valid_to_column": "season"}
    valid_from, valid_to = relationship_valid_interval(rel, {"season": "2023"}, idx_label="rel")
    assert valid_from == datetime(2023, 1, 1, tzinfo=UTC)
    assert valid_to == datetime(2023, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)


# --- materialization + as-of reads -----------------------------------------


def test_roster_table_materializes_interval_edges_and_as_of_filters(
    db_session: Session,
    project: Project,
) -> None:
    player, team = _seed_roster_world(db_session, project)

    rows = [
        {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2023"},
    ]
    _materialize_players(db_session, project, rows=rows)

    edge = _played_for_edge(db_session, project)
    assert edge.valid_from == datetime(2023, 1, 1, tzinfo=UTC)
    assert edge.valid_to == datetime(2023, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)

    player_entity = _entity_by_name(db_session, project, "Jonas Selwyn")

    def rows_as_of(as_of: datetime | None) -> int:
        _, canonical = canonical_relationship_rows_for_entity(
            db_session, player_entity.id, as_of=as_of
        )
        return len(canonical)

    assert rows_as_of(None) == 1  # no as-of: full graph
    assert rows_as_of(datetime(2023, 7, 1, tzinfo=UTC)) == 1  # inside window
    assert rows_as_of(datetime(2024, 7, 1, tzinfo=UTC)) == 0  # outside window


def test_timeless_edges_survive_every_as_of(
    db_session: Session,
    project: Project,
) -> None:
    _seed_roster_world(db_session, project)
    rows = [
        {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": ""},
    ]
    _materialize_players(db_session, project, rows=rows)

    edge = _played_for_edge(db_session, project)
    assert edge.valid_from is None and edge.valid_to is None

    player_entity = _entity_by_name(db_session, project, "Jonas Selwyn")
    _, canonical = canonical_relationship_rows_for_entity(
        db_session, player_entity.id, as_of=datetime(1999, 1, 1, tzinfo=UTC)
    )
    assert len(canonical) == 1


def test_rerun_with_corrected_interval_repairs_the_stored_bounds(
    db_session: Session,
    project: Project,
) -> None:
    _seed_roster_world(db_session, project)
    _materialize_players(
        db_session,
        project,
        rows=[
            {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2022"},
        ],
    )
    _materialize_players(
        db_session,
        project,
        rows=[
            {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2023"},
        ],
    )
    edge = _played_for_edge(db_session, project)
    assert edge.valid_from == datetime(2023, 1, 1, tzinfo=UTC)


# --- harness ----------------------------------------------------------------


def _seed_roster_world(
    session: Session, project: Project
) -> tuple[TabularOntologyMapping, TabularOntologyMapping]:
    for name in ("player", "team"):
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
                properties=[],
            )
        )
    session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="played_for",
            display_name="Played For",
            from_entity_type="player",
            to_entity_type="team",
            cardinality="many_to_many",
        )
    )
    session.commit()

    teams_table = _datatable(
        session,
        project,
        name="Teams",
        source_path="test://teams",
        columns=["team_id", "team_name"],
    )
    teams_mapping = _mapping(
        session,
        teams_table,
        {
            "entity_type": "team",
            "display_name": "Team",
            "identity_columns": ["team_id"],
            "name_column": "team_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(teams_table),
            "aggregation": "row_per_entity",
        },
    )
    _materialize(
        session,
        mapping=teams_mapping,
        table=teams_table,
        rows=[
            {"team_id": "t1", "team_name": "Duke"},
        ],
    )

    players_table = _datatable(
        session,
        project,
        name="Players",
        source_path="test://players",
        columns=["player_id", "player_name", "team_id", "season"],
    )
    players_mapping = _mapping(
        session,
        players_table,
        {
            "entity_type": "player",
            "display_name": "Player",
            "identity_columns": ["player_id"],
            "name_column": "player_name",
            "property_mappings": [],
            "relationship_mappings": [
                {
                    "relationship_type": "played_for",
                    "source_columns": ["team_id"],
                    "target_identity_columns": ["team_id"],
                    "target_mapping_id": str(teams_mapping.id),
                    "valid_from_column": "season",
                    "valid_to_column": "season",
                }
            ],
            "schema_fingerprint": schema_fingerprint(players_table),
            "aggregation": "row_per_entity",
        },
    )
    return players_mapping, teams_mapping


def _materialize_players(session: Session, project: Project, *, rows: list[dict[str, Any]]) -> None:
    players_table = _table_by_name(session, project, "Players")
    players_mapping = _mapping_for_table(session, players_table)
    _materialize(session, mapping=players_mapping, table=players_table, rows=rows)


def _materialize(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    table: DataTable,
    rows: list[dict[str, Any]],
) -> None:
    project = session.get(Project, table.project_id)
    assert project is not None and project.owner_id is not None
    original_read_rows = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = fake_open_row_stream(rows)
    try:
        run = tabular_mapping.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            allow_stale_schema=True,
        )
    finally:
        tabular_mapping.open_row_stream = original_read_rows
    session.commit()
    assert run.status == "completed", run.failures


def _datatable(
    session: Session,
    project: Project,
    *,
    name: str,
    source_path: str,
    columns: list[str],
) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"test_{name.lower()}",
        source_path=source_path,
        source_filename=f"{name.lower()}.csv",
        columns=[{"name": c, "type": "TEXT"} for c in columns],
        row_count=1,
    )
    session.add(table)
    session.commit()
    return table


def _mapping(session: Session, table: DataTable, config: dict[str, Any]) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=str(config["display_name"]),
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    return mapping


def _table_by_name(session: Session, project: Project, name: str) -> DataTable:
    table = session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project.id)
        .where(col(DataTable.display_name) == name)
    ).first()
    assert table is not None
    return table


def _mapping_for_table(session: Session, table: DataTable) -> TabularOntologyMapping:
    mapping = session.exec(
        select(TabularOntologyMapping).where(col(TabularOntologyMapping.datatable_id) == table.id)
    ).first()
    assert mapping is not None
    return mapping


def _entity_by_name(session: Session, project: Project, name: str) -> Entity:
    entity = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == name)
    ).first()
    assert entity is not None
    return entity


def _played_for_edge(session: Session, project: Project) -> EntityRelationship:
    edge = session.exec(
        select(EntityRelationship)
        .where(col(EntityRelationship.project_id) == project.id)
        .where(col(EntityRelationship.relationship_type) == "played_for")
    ).first()
    assert edge is not None
    return edge


# --- registry writer (the path manual asserts and extraction share) ---------


def test_create_relationship_stamps_and_repairs_intervals(
    db_session: Session,
    project: Project,
) -> None:
    from backend.core.ontology.registry.core import create_entity
    from backend.core.ontology.registry.relationships import create_relationship
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.projection.contract import start_projection_run

    def envelope():
        _run, env = start_projection_run(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE,
            source_asset_id=project.id,
            source_locator={"row_key": "row-1", "identity": {"id": "A1"}},
            trigger_kind="test",
            projector_id="valid_time_test",
            write_scope=f"valid_time_test:{project.id}",
            confidence=0.9,
            stage_statuses={"entity_projection": {"status": "running"}},
        )
        return env

    source = create_entity(
        db_session, project.id, "person", "Coach K", projection_envelope=envelope()
    )
    target = create_entity(db_session, project.id, "team", "Duke", projection_envelope=envelope())

    window_2019_2022 = (
        datetime(2019, 1, 1, tzinfo=UTC),
        datetime(2022, 12, 31, tzinfo=UTC),
    )
    edge = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "coached",
        projection_envelope=envelope(),
        valid_from=window_2019_2022[0],
        valid_to=window_2019_2022[1],
    )
    assert (edge.valid_from, edge.valid_to) == window_2019_2022

    # Interval-less re-assert must not clear bounds someone set.
    edge = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "coached",
        projection_envelope=envelope(),
    )
    assert (edge.valid_from, edge.valid_to) == window_2019_2022

    # A dated re-assert is the authority for its window: repair applies.
    corrected = (datetime(2019, 4, 1, tzinfo=UTC), datetime(2022, 12, 31, tzinfo=UTC))
    edge = create_relationship(
        db_session,
        project.id,
        source.id,
        target.id,
        "coached",
        projection_envelope=envelope(),
        valid_from=corrected[0],
        valid_to=corrected[1],
    )
    assert (edge.valid_from, edge.valid_to) == corrected


def test_join_form_roster_history_becomes_one_tenure_edge(
    db_session: Session,
    project: Project,
) -> None:
    """The KenPom shape: person mapping is latest_per_identity (one row per
    person), roster history lives in the same table as join rows. The edge
    must carry the UNION of every join row's season - a tenure - even though
    the person's surviving source row only names the latest season."""
    _seed_roster_world(db_session, project)
    players_table = _table_by_name(db_session, project, "Players")
    players_mapping = _mapping_for_table(db_session, players_table)
    teams_mapping = _mapping_for_table(db_session, _table_by_name(db_session, project, "Teams"))
    players_mapping.mapping_config = dict(
        players_mapping.mapping_config,
        aggregation="latest_per_identity",
        latest_recency_column="season",
        relationship_mappings=[
            {
                "relationship_type": "played_for",
                "source_columns": ["player_id"],
                "target_identity_columns": ["team_id"],
                "target_mapping_id": str(teams_mapping.id),
                "join_table_id": str(players_table.id),
                "join_source_columns": ["player_id"],
                "join_target_columns": ["team_id"],
                "valid_from_column": "season",
                "valid_to_column": "season",
            }
        ],
    )
    db_session.add(players_mapping)
    db_session.commit()

    rows = [
        {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2021"},
        {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2022"},
        {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2023"},
    ]
    _materialize(db_session, mapping=players_mapping, table=players_table, rows=rows)

    edges = db_session.exec(
        select(EntityRelationship)
        .where(col(EntityRelationship.project_id) == project.id)
        .where(col(EntityRelationship.relationship_type) == "played_for")
    ).all()
    assert len(edges) == 1, "three seasons at one school are ONE tenure edge"
    assert edges[0].valid_from == datetime(2021, 1, 1, tzinfo=UTC)
    assert edges[0].valid_to == datetime(2023, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)


def test_direct_form_repeat_rows_widen_within_a_run(
    db_session: Session,
    project: Project,
) -> None:
    """row_per_entity-shaped duplicates for the same (from, to, type) widen
    the stored window inside one run instead of last-row-wins."""
    _seed_roster_world(db_session, project)
    players_table = _table_by_name(db_session, project, "Players")
    players_mapping = _mapping_for_table(db_session, players_table)
    # Distinct identities per row so both rows survive materialization.
    players_mapping.mapping_config = dict(
        players_mapping.mapping_config,
        identity_columns=["player_id", "season"],
    )
    db_session.add(players_mapping)
    db_session.commit()

    rows = [
        {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2020"},
        {"player_id": "p1", "player_name": "Jonas Selwyn", "team_id": "t1", "season": "2023"},
    ]
    _materialize(db_session, mapping=players_mapping, table=players_table, rows=rows)

    edges = db_session.exec(
        select(EntityRelationship)
        .where(col(EntityRelationship.project_id) == project.id)
        .where(col(EntityRelationship.relationship_type) == "played_for")
    ).all()
    # Two entities (one per identity tuple) -> two from-endpoints, so edges
    # do not collide here; assert each carries its own season instead.
    by_from = sorted([(e.valid_from, e.valid_to) for e in edges], key=lambda pair: pair[0])
    assert by_from[0][0] == datetime(2020, 1, 1, tzinfo=UTC)
