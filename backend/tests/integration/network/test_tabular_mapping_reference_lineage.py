"""Mapping references follow the target mapping's lineage across new versions.

On 1 November 2026 an agent replaced the sports mapping of a project. Every
mapping that linked to it stored the old version's id and failed ("Target
mapping ... is not active"), and because two of them linked to each other,
re-approving either one with a fresh id broke the other: no order of edits
could fix the cycle. A reference now resolves to whichever version holds the
lineage's entities.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.lineage import (
    mappings_by_reference,
    resolve_mapping_reference,
)
from backend.modules.ontology.tabular_mapping.materialization.dependency_order import (
    dependency_ordered_mapping_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    lookup_target_mapping,
    resolved_mapping_dependency_ids,
)
from backend.modules.ontology.tabular_mapping.retirement import retire_tabular_mapping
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

pytestmark = pytest.mark.integration


def _approve(
    session: Session, project: Project, table: DataTable, config: dict[str, Any]
) -> TabularOntologyMapping:
    return approve_tabular_ontology_proposal(
        session,
        proposal=_proposal(session, table, config),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def _materialize(
    session: Session, project: Project, mapping: TabularOntologyMapping, table: DataTable
) -> None:
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures


def _plays_for(target: TabularOntologyMapping) -> dict[str, Any]:
    return {
        "relationship_type": "plays_for",
        "source_columns": ["team_id"],
        "target_mapping_id": str(target.id),
        "target_identity_columns": ["team_id"],
        "target_entity_type": "team",
    }


def _captained_by(target: TabularOntologyMapping) -> dict[str, Any]:
    return {
        "relationship_type": "captained_by",
        "source_columns": ["captain_id"],
        "target_mapping_id": str(target.id),
        "target_identity_columns": ["player_id"],
        "target_entity_type": "player",
    }


def _team_config(table: DataTable, *relationships: dict[str, Any]) -> dict[str, Any]:
    return {
        "entity_type": "team",
        "display_name": "Teams",
        "identity_columns": ["team_id"],
        "name_column": "team_name",
        "property_mappings": [{"property": "captain_id", "column": "captain_id"}],
        "relationship_mappings": list(relationships),
        "schema_fingerprint": schema_fingerprint(table),
    }


def _player_config(table: DataTable, *relationships: dict[str, Any]) -> dict[str, Any]:
    return {
        "entity_type": "player",
        "display_name": "Players",
        "identity_columns": ["player_id"],
        "name_column": "player_name",
        "property_mappings": [{"property": "team_id", "column": "team_id"}],
        "relationship_mappings": list(relationships),
        "schema_fingerprint": schema_fingerprint(table),
    }


@pytest.fixture
def league(db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch):
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "player"],
        relationship_types=[
            ("plays_for", "player", "team"),
            ("captained_by", "team", "player"),
        ],
    )
    teams = _datatable(
        db_session,
        project,
        name="Teams",
        columns=_columns("team_id", "team_name", "captain_id"),
        pk_columns=["team_id"],
        row_count=2,
    )
    players = _datatable(
        db_session,
        project,
        name="Players",
        columns=_columns("player_id", "player_name", "team_id"),
        pk_columns=["player_id"],
        row_count=2,
    )
    _patch_rows(
        monkeypatch,
        {
            teams.id: [
                {"team_id": "t1", "team_name": "Badgers", "captain_id": "p1"},
                {"team_id": "t2", "team_name": "Gophers", "captain_id": "p2"},
            ],
            players.id: [
                {"player_id": "p1", "player_name": "Ana", "team_id": "t1"},
                {"player_id": "p2", "player_name": "Ben", "team_id": "t2"},
            ],
        },
    )
    with principal_scope(AccessPrincipal("user", str(project.owner_id))):
        yield teams, players


def _by_name(session: Session, project: Project, entity_type: str) -> dict[str, Entity]:
    session.expire_all()
    return {
        entity.canonical_name: entity
        for entity in session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.entity_type) == entity_type,
                col(Entity.archived_at).is_(None),
            )
        ).all()
    }


def _edges(session: Session, project: Project, relationship_type: str) -> set[tuple[str, str]]:
    names = {
        entity.id: entity.canonical_name
        for entity in session.scalars(
            select(Entity).where(col(Entity.project_id) == project.id)
        ).all()
    }
    return {
        (names[edge.from_entity_id], names[edge.to_entity_id])
        for edge in session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.relationship_type) == relationship_type,
            )
        ).all()
    }


def _lookup(session: Session, project: Project, relationship: dict[str, Any]):
    return lookup_target_mapping(
        session, project_id=project.id, tenant_id=project.tenant_id, rel=relationship
    )


def test_replacing_a_target_keeps_its_dependents_valid(
    db_session: Session, project: Project, league
) -> None:
    teams, players = league
    team_v1 = _approve(db_session, project, teams, _team_config(teams))
    player_v1 = _approve(db_session, project, players, _player_config(players, _plays_for(team_v1)))
    _materialize(db_session, project, team_v1, teams)
    _materialize(db_session, project, player_v1, players)
    original_teams = _by_name(db_session, project, "team")

    # Replace the target: a new version supersedes the one the players name.
    team_v2 = _approve(db_session, project, teams, _team_config(teams))
    db_session.refresh(team_v1)
    assert team_v1.status == "superseded"
    assert player_v1.mapping_config["relationship_mappings"][0]["target_mapping_id"] == str(
        team_v1.id
    )
    assert team_v2.status == "active"
    assert _lookup(db_session, project, _plays_for(team_v1)).id == team_v2.id
    assert _lookup(db_session, project, _plays_for(team_v2)).id == team_v2.id
    assert team_v2.id in resolved_mapping_dependency_ids(
        db_session, mapping=player_v1, project_branch_id=None
    )

    # The dependent materializes unchanged, against the same team entities.
    _materialize(db_session, project, team_v2, teams)
    _materialize(db_session, project, player_v1, players)
    assert {name: entity.id for name, entity in _by_name(db_session, project, "team").items()} == {
        name: entity.id for name, entity in original_teams.items()
    }
    assert _edges(db_session, project, "plays_for") == {("Ana", "Badgers"), ("Ben", "Gophers")}

    # Re-approving the dependent with the reference it already stores is valid.
    player_v2 = _approve(db_session, project, players, _player_config(players, _plays_for(team_v1)))
    _materialize(db_session, project, player_v2, players)
    assert _edges(db_session, project, "plays_for") == {("Ana", "Badgers"), ("Ben", "Gophers")}

    # Retiring the target and mapping the table afresh continues the lineage.
    retire_tabular_mapping(
        db_session,
        mapping=team_v2,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        confirm_mapping_name=team_v2.name,
    )
    db_session.commit()
    team_v3 = _approve(db_session, project, teams, _team_config(teams))
    assert _lookup(db_session, project, _plays_for(team_v1)).id == team_v3.id

    # The editor and the audit readers see the stored id as the current version.
    by_reference = mappings_by_reference(
        db_session, [team_v3, player_v2], project_id=project.id, tenant_id=project.tenant_id
    )
    assert by_reference[team_v1.id] is team_v3


def test_mappings_that_reference_each_other_survive_replacement(
    db_session: Session, project: Project, league
) -> None:
    teams, players = league
    team_v1 = _approve(db_session, project, teams, _team_config(teams))
    player_v1 = _approve(db_session, project, players, _player_config(players, _plays_for(team_v1)))
    _materialize(db_session, project, team_v1, teams)
    _materialize(db_session, project, player_v1, players)
    # Close the cycle: teams now link to the player mapping that links to them.
    team_v2 = _approve(db_session, project, teams, _team_config(teams, _captained_by(player_v1)))
    assert team_v2.status == "active"
    assert _lookup(db_session, project, _plays_for(team_v1)).id == team_v2.id
    assert _lookup(db_session, project, _plays_for(team_v2)).id == team_v2.id

    # Replace the players while teams still name the version being replaced.
    player_v2 = _approve(db_session, project, players, _player_config(players, _plays_for(team_v1)))
    assert _lookup(db_session, project, _captained_by(player_v1)).id == player_v2.id
    # And replace teams again, with configs that keep naming the first versions.
    team_v3 = _approve(db_session, project, teams, _team_config(teams, _captained_by(player_v1)))

    assert resolved_mapping_dependency_ids(
        db_session, mapping=team_v3, project_branch_id=None
    ) == sorted({player_v1.id, player_v2.id}, key=str)
    assert resolved_mapping_dependency_ids(
        db_session, mapping=player_v2, project_branch_id=None
    ) == sorted({team_v1.id, team_v3.id}, key=str)
    snapshots = [
        {"mapping_id": team_v3.id, "mapping_config": team_v3.mapping_config},
        {"mapping_id": player_v2.id, "mapping_config": player_v2.mapping_config},
    ]
    # Stored ids name the first versions; only the lineage reveals the cycle.
    assert dependency_ordered_mapping_ids(snapshots)[1] == []
    _, cycle = dependency_ordered_mapping_ids(
        snapshots, {team_v1.id: team_v3.id, player_v1.id: player_v2.id}
    )
    assert cycle and set(cycle) <= {team_v3.id, player_v2.id}

    # Each side materializes against the other's current version.
    _materialize(db_session, project, team_v3, teams)
    _materialize(db_session, project, player_v2, players)
    assert _edges(db_session, project, "plays_for") == {("Ana", "Badgers"), ("Ben", "Gophers")}
    assert _edges(db_session, project, "captained_by") == {("Badgers", "Ana"), ("Gophers", "Ben")}


def test_a_lineage_that_moves_to_another_table_after_a_new_version_is_followed(
    db_session: Session, project: Project, league
) -> None:
    teams, players = league
    upgraded_teams = _datatable(
        db_session,
        project,
        name="Teams v2 run",
        columns=_columns("team_id", "team_name", "captain_id"),
        pk_columns=["team_id"],
        row_count=2,
    )
    team_v1 = _approve(db_session, project, teams, _team_config(teams))
    team_v2 = _approve(db_session, project, teams, _team_config(teams))
    moved = _approve(
        db_session,
        project,
        upgraded_teams,
        {**_team_config(upgraded_teams), "replaces_mapping_id": str(team_v2.id)},
    )
    reference = {**_plays_for(team_v1), "target_datatable_id": str(teams.id)}

    assert _lookup(db_session, project, reference).id == moved.id
    # A dependent that stores the old version and its old table stays approvable.
    player = _approve(db_session, project, players, _player_config(players, reference))
    assert team_v2.id != moved.id
    assert moved.id in resolved_mapping_dependency_ids(
        db_session, mapping=player, project_branch_id=None
    )


def _retire(session: Session, project: Project, mapping: TabularOntologyMapping) -> None:
    retire_tabular_mapping(
        session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        confirm_mapping_name=mapping.name,
    )
    session.commit()


def test_a_retired_lineage_keeps_its_records_linkable(
    db_session: Session, project: Project, league
) -> None:
    """Retiring stops materialization only; the records it wrote still take links.

    A coach roster import wrote programs, then every mapping on
    that table was retired. Schools could not link to the programs because the
    lineage had no active version. A later version approved and retired without
    ever materializing (one whose run was cancelled) has no source
    snapshot, so links go through the version that materialized.
    """

    teams, players = league
    team_v1 = _approve(db_session, project, teams, _team_config(teams))
    _materialize(db_session, project, team_v1, teams)
    _retire(db_session, project, team_v1)
    team_v2 = _approve(db_session, project, teams, _team_config(teams))
    _retire(db_session, project, team_v2)
    teams_before = {
        name: entity.id for name, entity in _by_name(db_session, project, "team").items()
    }

    # The stored reference still names no active mapping for dependency order.
    assert (
        resolve_mapping_reference(
            db_session, team_v1.id, project_id=project.id, tenant_id=project.tenant_id
        )
        is None
    )
    # The version that materialized pins the target snapshot, not the newer
    # version retired before it ever ran.
    assert _lookup(db_session, project, _plays_for(team_v1)).id == team_v1.id
    assert _lookup(db_session, project, _plays_for(team_v2)).id == team_v1.id
    table_reference = {
        key: value for key, value in _plays_for(team_v1).items() if key != "target_mapping_id"
    }
    table_reference["target_datatable_id"] = str(teams.id)
    assert _lookup(db_session, project, table_reference).id == team_v1.id

    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="team-links")
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        assert _lookup(db_session, project, _plays_for(team_v2)).id == team_v1.id

    # Approval infers the target type through the retired lineage too.
    untyped = {
        key: value for key, value in _plays_for(team_v1).items() if key != "target_entity_type"
    }
    player = _approve(db_session, project, players, _player_config(players, untyped))
    _materialize(db_session, project, player, players)

    teams_after = {
        name: entity.id for name, entity in _by_name(db_session, project, "team").items()
    }
    assert teams_after == teams_before
    assert _edges(db_session, project, "plays_for") == {("Ana", "Badgers"), ("Ben", "Gophers")}


def test_a_reference_whose_lineage_was_purged_fails_plainly(
    db_session: Session, project: Project, league
) -> None:
    teams, players = league
    team = _approve(db_session, project, teams, _team_config(teams))
    _retire(db_session, project, team)
    # The purge worker's end state: the mapping's outputs are gone.
    team.status = "purged"
    db_session.add(team)
    db_session.commit()

    assert (
        resolve_mapping_reference(
            db_session, team.id, project_id=project.id, tenant_id=project.tenant_id
        )
        is None
    )
    with pytest.raises(MappingValidationError, match="no active mapping took over"):
        _lookup(db_session, project, _plays_for(team))
    with pytest.raises(MappingValidationError, match="no active mapping took over"):
        _approve(db_session, project, players, _player_config(players, _plays_for(team)))
