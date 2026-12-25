"""A tabular mapping may link its rows to entities another project of the tenant owns."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    require_readable_foreign_targets,
)
from backend.modules.ontology.tabular_mapping.materialization import row_relationships
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    MappingValidationError,
    _columns,
    _datatable,
    _patch_rows,
    _proposal,
    _seed_ontology,
    approve_tabular_ontology_proposal,
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)
from backend.tests.support.cross_project_world import add_project

pytestmark = pytest.mark.integration


def _approve(session: Session, project: Project, table, config: dict[str, Any]):
    return approve_tabular_ontology_proposal(
        session,
        proposal=_proposal(session, table, config),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def _run(session: Session, project: Project, mapping, table):
    return materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def _team_config(table) -> dict[str, Any]:
    return {
        "entity_type": "team",
        "display_name": "Teams",
        "identity_columns": ["team_id"],
        "name_column": "team_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }


def _player_config(
    table, owner: Project, target: TabularOntologyMapping, **extra
) -> dict[str, Any]:
    return {
        "entity_type": "player",
        "display_name": "Players",
        "identity_columns": ["player_id"],
        "name_column": "player_name",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "plays_for",
                "source_columns": ["team_id"],
                "target_mapping_id": str(target.id),
                "target_identity_columns": ["team_id"],
                "target_entity_type": "team",
                "target_project_id": str(owner.id),
                **extra,
            }
        ],
        "schema_fingerprint": schema_fingerprint(table),
    }


@pytest.fixture
def league(db_session: Session, project: Project, admin_user, monkeypatch):
    """The owner project holds teams; the home project holds players that point at them."""

    owner = add_project(db_session, admin_user.id, "League owner")
    db_session.commit()
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=owner.id,
        entity_types=["team"],
    )
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["player"],
        relationship_types=[("plays_for", "player", "team")],
    )
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .values(to_type_project_id=owner.id)
    )
    db_session.commit()
    teams = _datatable(
        db_session,
        owner,
        name="Teams",
        columns=_columns("team_id", "team_name"),
        pk_columns=["team_id"],
        row_count=2,
    )
    players = _datatable(
        db_session,
        project,
        name="Players",
        columns=_columns("player_id", "player_name", "team_id"),
        pk_columns=["player_id"],
        row_count=3,
    )
    _patch_rows(
        monkeypatch,
        {
            teams.id: [
                {"team_id": "t1", "team_name": "Badgers"},
                {"team_id": "t2", "team_name": "Gophers"},
            ],
            players.id: [
                {"player_id": "p1", "player_name": "Ana", "team_id": "t1"},
                {"player_id": "p2", "player_name": "Ben", "team_id": "t2"},
                {"player_id": "p3", "player_name": "Cal", "team_id": "t9"},
            ],
        },
    )
    team_mapping = _approve(db_session, owner, teams, _team_config(teams))
    assert _run(db_session, owner, team_mapping, teams).status == "completed"
    return owner, teams, players, team_mapping


def _entities(session: Session, project: Project) -> dict[str, Entity]:
    session.expire_all()
    return {
        entity.canonical_name: entity
        for entity in session.scalars(select(Entity).where(col(Entity.project_id) == project.id))
    }


def test_rows_link_to_the_owning_projects_entities_and_a_missing_target_stays_unresolved(
    db_session: Session, project: Project, league
) -> None:
    owner, _teams, players, team_mapping = league
    mapping = _approve(db_session, project, players, _player_config(players, owner, team_mapping))

    run = _run(db_session, project, mapping, players)

    assert run.status == "completed", run.failures
    teams = _entities(db_session, owner)
    people = _entities(db_session, project)
    edges = {
        (edge.from_entity_id, edge.to_entity_id): edge
        for edge in db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.relationship_type) == "plays_for"
            )
        )
    }
    assert set(edges) == {
        (people["Ana"].id, teams["Badgers"].id),
        (people["Ben"].id, teams["Gophers"].id),
    }
    assert {edge.project_id for edge in edges.values()} == {project.id}
    assert {edge.to_entity_project_id for edge in edges.values()} == {owner.id}
    # Cal's team does not exist in the owner: the run records it as unresolved and
    # nothing is created for it there.
    assert run.unresolved_target_count == 1
    assert set(teams) == {"Badgers", "Gophers"}
    assert "t9" not in {entity.canonical_name for entity in people.values()}


def test_a_target_the_owner_archives_mid_run_is_unresolved_and_the_run_completes(
    db_session: Session, project: Project, league, monkeypatch
) -> None:
    owner, _teams, players, team_mapping = league
    gophers = _entities(db_session, owner)["Gophers"]
    mapping = _approve(db_session, project, players, _player_config(players, owner, team_mapping))
    guard = row_relationships.skips_archived_foreign_target

    def archive_after_resolution(session: Session, **kwargs: Any) -> bool:
        # The owner archives Gophers after the run resolved its targets.
        if kwargs["target"].id == gophers.id:
            session.execute(
                text("UPDATE entities SET archived_at = now() WHERE id = :id"), {"id": gophers.id}
            )
        return guard(session, **kwargs)

    monkeypatch.setattr(
        row_relationships, "skips_archived_foreign_target", archive_after_resolution
    )
    run = _run(db_session, project, mapping, players)
    db_session.commit()

    assert run.status == "completed", run.failures
    people, teams = _entities(db_session, project), _entities(db_session, owner)
    edges = {
        (edge.from_entity_id, edge.to_entity_id)
        for edge in db_session.scalars(select(EntityRelationship))
    }
    assert edges == {(people["Ana"].id, teams["Badgers"].id)}
    assert run.unresolved_target_count == 2
    stage = (
        db_session.scalars(
            select(OntologyProjectionRun)
            .where(col(OntologyProjectionRun.project_id) == project.id)
            .order_by(col(OntologyProjectionRun.started_at).desc())
            .limit(1)
        )
        .one()
        .stage_statuses["deterministic_relationship_projection"]
    )
    # The deleted team and the one that never existed read the same, by count and
    # a value-free reason: the report does not say which of the owner's records exist.
    assert stage["details"]["unresolved_target_samples"] == [
        {"relationship_type": "plays_for", "reason": "target not resolved"}
    ]


def test_the_placeholder_policy_never_creates_an_entity_in_the_other_project(
    db_session: Session, project: Project, league
) -> None:
    owner, _teams, players, team_mapping = league
    policy = {
        "mode": "scoped_entity",
        "entity_type": "team",
        "identity_columns": ["team_id"],
        "name_column": "team_id",
    }
    config = _player_config(players, owner, team_mapping, unresolved_target_policy=policy)
    mapping = _approve(db_session, project, players, config)

    run = _run(db_session, project, mapping, players)

    assert run.status == "completed", run.failures
    assert run.unresolved_target_count == 1
    assert set(_entities(db_session, owner)) == {"Badgers", "Gophers"}
    assert not [
        entity for entity in _entities(db_session, project).values() if entity.entity_type == "team"
    ]


def test_aggregated_source_rows_link_each_foreign_target(
    db_session: Session, project: Project, league, monkeypatch
) -> None:
    owner, teams_table, players, team_mapping = league
    _patch_rows(
        monkeypatch,
        {
            teams_table.id: [
                {"team_id": "t1", "team_name": "Badgers"},
                {"team_id": "t2", "team_name": "Gophers"},
            ],
            players.id: [
                {"player_id": "p1", "player_name": "Ana", "team_id": "t1"},
                {"player_id": "p1", "player_name": "Ana", "team_id": "t2"},
                {"player_id": "p1", "player_name": "Ana", "team_id": "missing"},
            ],
        },
    )
    # One player row per team: a multi-valued type keeps every row's target
    # (a single-valued one keeps only the latest row's).
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .values(cardinality="many_to_many")
    )
    db_session.commit()
    config = _player_config(players, owner, team_mapping)
    config["aggregation"] = "aggregate_per_identity"
    mapping = _approve(db_session, project, players, config)

    run = _run(db_session, project, mapping, players)

    assert run.status == "completed", run.failures
    people, teams = _entities(db_session, project), _entities(db_session, owner)
    edges = list(db_session.scalars(select(EntityRelationship)))
    assert {(edge.from_entity_id, edge.to_entity_id) for edge in edges} == {
        (people["Ana"].id, teams["Badgers"].id),
        (people["Ana"].id, teams["Gophers"].id),
    }
    assert run.unresolved_target_count == 1


def test_time_series_source_rows_link_each_foreign_target(
    db_session: Session, project: Project, league, monkeypatch
) -> None:
    owner, teams_table, _players, team_mapping = league
    # The row-stream fixture has no persisted parquet transaction for cache building.
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.batching._build_time_series_cache",
        lambda _writer: None,
    )
    table = _datatable(
        db_session,
        project,
        name="Player seasons",
        columns=_columns("player_id", "player_name", "team_id", "season", "score"),
        row_count=2,
    )
    _patch_rows(
        monkeypatch,
        {
            teams_table.id: [
                {"team_id": "t1", "team_name": "Badgers"},
                {"team_id": "t2", "team_name": "Gophers"},
            ],
            table.id: [
                {
                    "player_id": "p1",
                    "player_name": "Ana",
                    "team_id": "t1",
                    "season": "2023-01-01",
                    "score": "1",
                },
                {
                    "player_id": "p1",
                    "player_name": "Ana",
                    "team_id": "t2",
                    "season": "2024-01-01",
                    "score": "2",
                },
            ],
        },
    )
    config = _player_config(table, owner, team_mapping)
    config.update(
        aggregation="time_series",
        time_series_properties=[
            {
                "property": "score",
                "timestamp_column": "season",
                "value_column": "score",
                "value_type": "number",
            }
        ],
    )
    mapping = _approve(db_session, project, table, config)

    run = _run(db_session, project, mapping, table)

    assert run.status == "completed", run.failures
    people, teams = _entities(db_session, project), _entities(db_session, owner)
    edges = list(db_session.scalars(select(EntityRelationship)))
    assert {(edge.from_entity_id, edge.to_entity_id) for edge in edges} == {
        (people["Ana"].id, teams["Badgers"].id),
        (people["Ana"].id, teams["Gophers"].id),
    }


def test_a_merge_in_the_owning_project_redirects_the_link_on_the_next_run(
    db_session: Session, project: Project, league
) -> None:
    from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
        persist_effective_memberships,
    )
    from backend.tests.support.merged_entities import merge_into

    owner, _teams, players, team_mapping = league
    teams = _entities(db_session, owner)
    revision = merge_into(db_session, owner, teams["Gophers"], teams["Badgers"])
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()
    mapping = _approve(db_session, project, players, _player_config(players, owner, team_mapping))

    run = _run(db_session, project, mapping, players)

    assert run.status == "completed", run.failures
    people = _entities(db_session, project)
    targets = {
        edge.from_entity_id: edge.to_entity_id
        for edge in db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.relationship_type) == "plays_for"
            )
        )
    }
    assert targets[people["Ana"].id] == teams["Gophers"].id


def test_saving_names_the_project_the_writer_cannot_read(
    db_session: Session, project: Project, league, monkeypatch
) -> None:
    from fastapi import HTTPException

    owner, _teams, players, team_mapping = league

    def refuse(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="Project not found")

    monkeypatch.setattr("backend.core.auth.asset_capability.verify_project_capability", refuse)

    with pytest.raises(MappingValidationError, match=f"you cannot read project {owner.id}"):
        require_readable_foreign_targets(
            db_session,
            user_or_id=project.owner_id,
            project_id=project.id,
            mapping_config=_player_config(players, owner, team_mapping),
        )


def test_saving_refuses_a_type_the_target_project_does_not_have(
    db_session: Session, project: Project, league
) -> None:
    owner, _teams, players, team_mapping = league
    config = _player_config(players, owner, team_mapping)
    db_session.execute(
        TabularOntologyMapping.__table__.update()
        .where(col(TabularOntologyMapping.id) == team_mapping.id)
        .values(mapping_config={**team_mapping.mapping_config, "entity_type": "squad"})
    )
    db_session.commit()
    db_session.expire_all()

    with pytest.raises(MappingValidationError, match="'squad' does not exist"):
        _approve(db_session, project, players, config)


def test_saving_refuses_a_project_of_another_tenant(
    db_session: Session, project: Project, league, provisioned_tenant, admin_user
) -> None:
    owner, _teams, players, team_mapping = league
    outsider = add_project(db_session, admin_user.id, "Elsewhere", provisioned_tenant.id)
    db_session.commit()
    config = _player_config(players, owner, team_mapping)
    config["relationship_mappings"][0]["target_project_id"] = str(outsider.id)

    with pytest.raises(MappingValidationError, match="not exist in this project's organization"):
        _approve(db_session, project, players, config)


def test_saving_refuses_a_target_project_the_relationship_type_does_not_declare(
    db_session: Session, project: Project, league, admin_user
) -> None:
    owner, _teams, players, team_mapping = league
    other = add_project(db_session, admin_user.id, "Another owner")
    db_session.commit()
    config = _player_config(players, other, team_mapping)

    with pytest.raises(MappingValidationError, match="does not declare project"):
        _approve(db_session, project, players, config)


def test_a_type_whose_target_side_takes_any_kind_links_the_owners_mapping(
    db_session: Session, project: Project, league
) -> None:
    owner, _teams, players, team_mapping = league
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .values(to_entity_type=ENTITY_TYPE_WILDCARD)
    )
    db_session.commit()

    mapping = _approve(db_session, project, players, _player_config(players, owner, team_mapping))
    run = _run(db_session, project, mapping, players)

    assert run.status == "completed", run.failures
    teams = _entities(db_session, owner)
    linked = {
        edge.to_entity_id
        for edge in db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.relationship_type) == "plays_for"
            )
        )
    }
    assert linked == {teams["Badgers"].id, teams["Gophers"].id}


def test_naming_the_mappings_own_project_is_the_same_as_naming_none(
    db_session: Session, project: Project, league
) -> None:
    owner, _teams, players, team_mapping = league
    config = _player_config(players, owner, team_mapping)
    config["relationship_mappings"][0]["target_project_id"] = str(project.id)
    local_teams = _datatable(
        db_session, project, name="Local teams", columns=_columns("team_id"), row_count=0
    )
    # A target of the mapping's own project is not a foreign target: the validator
    # drops the key rather than treating the project as another one.
    from backend.modules.ontology.tabular_mapping.foreign_targets import foreign_target_project

    assert foreign_target_project(config["relationship_mappings"][0], project.id) is None
    assert local_teams.project_id == project.id
