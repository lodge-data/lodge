"""Join-table (many-to-many) relationship mapping materialization tests.

The join form was previously accepted-and-ignored: the materializer fell
back to matching the SOURCE identity value directly against the target
identity, so a teams->venues junction produced edges only where a team id
accidentally collided with a venue id. These tests pin the real join hop,
its fan-out, its tolerance for numeric type skew between independently
ingested tables, and the validator's rejection of the half-configured and
unknown-key forms that used to slip through silently.
"""

# ruff: noqa: F403,F405

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm.attributes import flag_modified

import backend.modules.ontology.tabular_mapping as tabular_mapping_service
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table


def _team_venue_fixture(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    *,
    join_rows: list[dict[str, Any]],
    team_rows: list[dict[str, Any]] | None = None,
    venue_rows: list[dict[str, Any]] | None = None,
):
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "venue"],
        relationship_types=[("home_venue_for_team", "team", "venue")],
    )
    venue_table = _datatable(
        db_session,
        project,
        name="Venues",
        columns=_columns("id", "name"),
        pk_columns=["id"],
        row_count=2,
    )
    venue_mapping = _mapping(
        db_session,
        venue_table,
        entity_type="venue",
        identity_columns=["id"],
        name_column="name",
    )
    join_table = _datatable(
        db_session,
        project,
        name="Team Venue Links",
        columns=_columns("team_id", "venue_id"),
        row_count=len(join_rows),
    )
    team_table = _datatable(
        db_session,
        project,
        name="Teams",
        columns=_columns("id", "school"),
        pk_columns=["id"],
        row_count=2,
    )
    team_mapping = _mapping(
        db_session,
        team_table,
        entity_type="team",
        identity_columns=["id"],
        name_column="school",
        relationship_mappings=[
            {
                "relationship_type": "home_venue_for_team",
                "source_columns": ["id"],
                "target_mapping_id": str(venue_mapping.id),
                "target_identity_columns": ["id"],
                "target_entity_type": "venue",
                "join_table_id": str(join_table.id),
                "join_source_columns": ["team_id"],
                "join_target_columns": ["venue_id"],
            }
        ],
    )
    _patch_rows(
        monkeypatch,
        {
            venue_table.id: venue_rows
            if venue_rows is not None
            else [
                {"id": "347", "name": "Camp Randall Stadium"},
                {"id": "512", "name": "Kinnick Stadium"},
            ],
            team_table.id: team_rows
            if team_rows is not None
            else [
                {"id": "275", "school": "Wisconsin"},
                {"id": "2294", "school": "Iowa"},
            ],
            join_table.id: join_rows,
        },
    )
    return venue_table, venue_mapping, team_table, team_mapping, join_table


def _materialize_both(
    db_session: Session,
    project: Project,
    *,
    venue_mapping,
    venue_table,
    team_mapping,
    team_table,
):
    venue_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=venue_mapping,
        datatable=venue_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    team_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=team_mapping,
        datatable=team_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert venue_run.status == "completed", venue_run.failures
    assert team_run.status == "completed", team_run.failures
    return venue_run, team_run


def _edges_by_name(db_session: Session, project: Project) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for edge in db_session.scalars(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project.id,
            col(EntityRelationship.relationship_type) == "home_venue_for_team",
        )
    ):
        from_entity = db_session.get(Entity, edge.from_entity_id)
        to_entity = db_session.get(Entity, edge.to_entity_id)
        pairs.add((from_entity.canonical_name, to_entity.canonical_name))
    return pairs


def test_join_table_relationship_materializes_every_join_row(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No id collision between 275/2294 and 347/512: every edge below can
    only exist if the join hop is real. One team fans out to two venues."""
    venue_table, venue_mapping, team_table, team_mapping, join_table = _team_venue_fixture(
        db_session,
        project,
        monkeypatch,
        join_rows=[
            {"team_id": "275", "venue_id": "347"},
            {"team_id": "275", "venue_id": "512"},
            {"team_id": "2294", "venue_id": "512"},
        ],
    )
    _materialize_both(
        db_session,
        project,
        venue_mapping=venue_mapping,
        venue_table=venue_table,
        team_mapping=team_mapping,
        team_table=team_table,
    )
    assert _edges_by_name(db_session, project) == {
        ("Wisconsin", "Camp Randall Stadium"),
        ("Wisconsin", "Kinnick Stadium"),
        ("Iowa", "Kinnick Stadium"),
    }
    contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == team_mapping.id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
        )
    )
    assert len(contributions) == 3
    assert sorted(row.source_columns["id"] for row in contributions) == ["2294", "275", "275"]
    edge = db_session.scalars(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project.id,
            col(EntityRelationship.relationship_type) == "home_venue_for_team",
        )
    ).first()
    assert edge.properties["_tabular"]["join_table_id"] == str(join_table.id)


def test_bundled_join_table_compiles_matches_natively(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    venue_rows = [
        {"id": "347", "name": "Camp Randall Stadium"},
        {"id": "512", "name": "Kinnick Stadium"},
    ]
    team_rows = [
        {"id": "275", "school": "Wisconsin"},
        {"id": "2294", "school": "Iowa"},
    ]
    join_rows = [
        {"team_id": "275", "venue_id": "347"},
        {"team_id": "275", "venue_id": "512"},
        {"team_id": "2294", "venue_id": "512"},
    ]
    venue_table, venue_mapping, team_table, team_mapping, join_table = _team_venue_fixture(
        db_session,
        project,
        monkeypatch,
        join_rows=join_rows,
        team_rows=team_rows,
        venue_rows=venue_rows,
    )
    team_mapping.mapping_config = {
        **team_mapping.mapping_config,
        "property_provenance_mode": "row",
    }
    flag_modified(team_mapping, "mapping_config")
    db_session.add(team_mapping)
    db_session.commit()
    monkeypatch.setattr(
        tabular_mapping_service,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table(
            {venue_table.id: venue_rows, team_table.id: team_rows, join_table.id: join_rows}
        ),
    )
    _venue_run, team_run = _materialize_both(
        db_session,
        project,
        venue_mapping=venue_mapping,
        venue_table=venue_table,
        team_mapping=team_mapping,
        team_table=team_table,
    )
    timings = (team_run.execution_options or {})["stage_timings"]
    assert timings["items"]["runtime.relationship_join_target_arrow_transfer"] == 3
    assert timings["items"]["runtime.relationship_join_and_uuid_native"] == 3
    assert (
        db_session.execute(
            text(
                "SELECT count(*) FROM ontology_relationship_edges "
                "WHERE project_id = :project_id AND relationship_type = 'home_venue_for_team'"
            ),
            {"project_id": project.id},
        ).scalar_one()
        == 3
    )


def test_join_table_relationship_rerun_is_idempotent(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    venue_table, venue_mapping, team_table, team_mapping, join_table = _team_venue_fixture(
        db_session,
        project,
        monkeypatch,
        join_rows=[{"team_id": "275", "venue_id": "347"}],
    )
    _materialize_both(
        db_session,
        project,
        venue_mapping=venue_mapping,
        venue_table=venue_table,
        team_mapping=team_mapping,
        team_table=team_table,
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=team_mapping,
        datatable=team_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    assert rerun.status == "completed"
    assert _edges_by_name(db_session, project) == {("Wisconsin", "Camp Randall Stadium")}


def test_join_table_relationship_tolerates_numeric_type_skew(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Independently ingested tables type the same id differently: the
    source carries int ids, the join table integral floats. The join hop
    must still match, and the target identity must hash the way the
    target table's own int rows hashed it."""
    venue_table, venue_mapping, team_table, team_mapping, join_table = _team_venue_fixture(
        db_session,
        project,
        monkeypatch,
        join_rows=[{"team_id": 275.0, "venue_id": 347.0}],
        team_rows=[{"id": 275, "school": "Wisconsin"}],
        venue_rows=[{"id": 347, "name": "Camp Randall Stadium"}],
    )
    for table in (venue_table, team_table):
        table.columns = [
            {**column, "type": "BIGINT" if column["name"] == "id" else column["type"]}
            for column in table.columns
        ]
    join_table.columns = [{**column, "type": "DOUBLE"} for column in join_table.columns]
    for table, mapping in ((venue_table, venue_mapping), (team_table, team_mapping)):
        fingerprint = tabular_mapping_service.schema_fingerprint(table)
        mapping.schema_fingerprint = fingerprint
        mapping.mapping_config = {**mapping.mapping_config, "schema_fingerprint": fingerprint}
    db_session.add_all([venue_table, team_table, join_table, venue_mapping, team_mapping])
    db_session.commit()
    _materialize_both(
        db_session,
        project,
        venue_mapping=venue_mapping,
        venue_table=venue_table,
        team_mapping=team_mapping,
        team_table=team_table,
    )
    assert _edges_by_name(db_session, project) == {("Wisconsin", "Camp Randall Stadium")}


def test_relationship_mapping_rejects_unknown_keys(db_session: Session, project: Project) -> None:
    """The accepted-and-ignored failure mode: a key the materializer does
    not implement must fail validation, not silently change semantics."""
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "venue"],
        relationship_types=[("home_venue_for_team", "team", "venue")],
    )
    venue_table = _datatable(
        db_session, project, name="Venues U", columns=_columns("id", "name"), pk_columns=["id"]
    )
    venue_mapping = _mapping(
        db_session,
        venue_table,
        entity_type="venue",
        identity_columns=["id"],
        name_column="name",
    )
    team_table = _datatable(
        db_session, project, name="Teams U", columns=_columns("id", "school"), pk_columns=["id"]
    )
    with pytest.raises(MappingValidationError, match="unsupported key"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=team_table,
            tenant_id=project.tenant_id,
            mapping_config={
                "entity_type": "team",
                "identity_columns": ["id"],
                "name_column": "school",
                "property_mappings": [],
                "relationship_mappings": [
                    {
                        "relationship_type": "home_venue_for_team",
                        "source_columns": ["id"],
                        "target_mapping_id": str(venue_mapping.id),
                        "target_identity_columns": ["id"],
                        "bridge_table": "made-up-key",
                    }
                ],
                "schema_fingerprint": schema_fingerprint(team_table),
            },
        )


def test_relationship_mapping_rejects_partial_join_config(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "venue"],
        relationship_types=[("home_venue_for_team", "team", "venue")],
    )
    venue_table = _datatable(
        db_session, project, name="Venues P", columns=_columns("id", "name"), pk_columns=["id"]
    )
    venue_mapping = _mapping(
        db_session,
        venue_table,
        entity_type="venue",
        identity_columns=["id"],
        name_column="name",
    )
    join_table = _datatable(
        db_session, project, name="Links P", columns=_columns("team_id", "venue_id")
    )
    team_table = _datatable(
        db_session, project, name="Teams P", columns=_columns("id", "school"), pk_columns=["id"]
    )
    with pytest.raises(MappingValidationError, match="join-table form requires"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=team_table,
            tenant_id=project.tenant_id,
            mapping_config={
                "entity_type": "team",
                "identity_columns": ["id"],
                "name_column": "school",
                "property_mappings": [],
                "relationship_mappings": [
                    {
                        "relationship_type": "home_venue_for_team",
                        "source_columns": ["id"],
                        "target_mapping_id": str(venue_mapping.id),
                        "target_identity_columns": ["id"],
                        "join_table_id": str(join_table.id),
                    }
                ],
                "schema_fingerprint": schema_fingerprint(team_table),
            },
        )


def test_relationship_mapping_rejects_join_column_missing_from_join_table(
    db_session: Session, project: Project
) -> None:
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "venue"],
        relationship_types=[("home_venue_for_team", "team", "venue")],
    )
    venue_table = _datatable(
        db_session, project, name="Venues C", columns=_columns("id", "name"), pk_columns=["id"]
    )
    venue_mapping = _mapping(
        db_session,
        venue_table,
        entity_type="venue",
        identity_columns=["id"],
        name_column="name",
    )
    join_table = _datatable(
        db_session, project, name="Links C", columns=_columns("team_id", "venue_id")
    )
    team_table = _datatable(
        db_session, project, name="Teams C", columns=_columns("id", "school"), pk_columns=["id"]
    )
    with pytest.raises(MappingValidationError, match="join table columns"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=team_table,
            tenant_id=project.tenant_id,
            mapping_config={
                "entity_type": "team",
                "identity_columns": ["id"],
                "name_column": "school",
                "property_mappings": [],
                "relationship_mappings": [
                    {
                        "relationship_type": "home_venue_for_team",
                        "source_columns": ["id"],
                        "target_mapping_id": str(venue_mapping.id),
                        "target_identity_columns": ["id"],
                        "join_table_id": str(join_table.id),
                        "join_source_columns": ["not_a_column"],
                        "join_target_columns": ["venue_id"],
                    }
                ],
                "schema_fingerprint": schema_fingerprint(team_table),
            },
        )
