"""A later entity copy must not resurrect a deleted relationship."""

import pytest
from sqlmodel import select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.ontology.operations.object_state import (
    ensure_branch_entities,
    ensure_branch_entity,
)
from backend.modules.project_branches.copy_on_write import (
    branch_kind_scope_clause,
    record_branch_deletion,
)


@pytest.mark.integration
@pytest.mark.parametrize("batch", [False, True])
def test_copying_an_endpoint_preserves_a_deleted_relationship(db_session, project, batch):
    game = Entity(project_id=project.id, tenant_id=project.tenant_id,
                  entity_type="game", canonical_name="Game")
    old_team = Entity(project_id=project.id, tenant_id=project.tenant_id,
                      entity_type="team", canonical_name="Old team")
    correct_team = Entity(project_id=project.id, tenant_id=project.tenant_id,
                          entity_type="team", canonical_name="Correct team")
    db_session.add_all([game, old_team, correct_team])
    db_session.flush()
    wrong = EntityRelationship(project_id=project.id, tenant_id=project.tenant_id,
                               from_entity_id=game.id, to_entity_id=old_team.id,
                               relationship_type="home_team")
    right = EntityRelationship(project_id=project.id, tenant_id=project.tenant_id,
                               from_entity_id=game.id, to_entity_id=correct_team.id,
                               relationship_type="home_team")
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Repair")
    db_session.add_all([wrong, right, branch])
    db_session.commit()
    game_id, team_id, wrong_id, branch_id = game.id, old_team.id, wrong.id, branch.id
    with selected_branch_scope(branch_id):
        working_game = ensure_branch_entity(db_session, game)
        db_session.flush()
        wrong_copy = db_session.exec(
            select(EntityRelationship).where(
                EntityRelationship.from_entity_id == working_game.id,
                EntityRelationship.to_entity_id == team_id,
            )
        ).one()
        record_branch_deletion(
            db_session, wrong_copy, resource_kind="relationship", display_name="home_team"
        )
        db_session.flush()
        if batch:
            ensure_branch_entities(db_session, [old_team])
        else:
            ensure_branch_entity(db_session, old_team)
        db_session.flush()
        changes = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch_id,
                ProjectBranchChange.resource_kind == "relationship",
                ProjectBranchChange.logical_resource_id == wrong_id,
            ).execution_options(include_all_project_branches=True)
        ).all()
        assert [x.change_type for x in changes] == ["deleted"]
        edges = db_session.exec(
            select(EntityRelationship).where(
                EntityRelationship.project_id == project.id,
                branch_kind_scope_clause(EntityRelationship, resource_kind="relationship"),
            ).execution_options(include_all_project_branches=True)
        ).all()
        assert len(edges) == 1
        assert edges[0].from_entity_id == working_game.id
        assert edges[0].to_entity_id == correct_team.id
    db_session.expire_all()
    assert db_session.get(EntityRelationship, wrong_id).from_entity_id == game_id
