"""Regression coverage for branch graph overlays and their recovery path."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.read_model_entities import active_entities_for_project
from backend.modules.project_branches.branch_checks import branch_checks
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_branch_deletion,
)
from backend.modules.project_branches.discard import discard_uncommitted_graph_changes
from backend.tests.support.alert_seed_helpers import operation_run, operation_type

pytestmark = pytest.mark.unit


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"graph-recovery-{uuid.uuid4().hex[:8]}",
    )
    session.add(branch)
    session.commit()
    return branch


def _entity(project: Project, index: int) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name=f"Athlete {index:03d}",
        aliases=[],
        properties={"roster_id": f"R{index:03d}"},
        mention_count=1,
        source_locator={"row": index},
    )


def test_copy_on_write_suppression_happens_before_entity_pagination(
    db_session: Session,
    project: Project,
) -> None:
    athletes = [_entity(project, index) for index in range(204)]
    db_session.add_all(athletes)
    db_session.commit()
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            athletes[0],
            resource_kind="entity",
            display_name=athletes[0].canonical_name,
        )
        working.properties = {**working.properties, "summary": "branch edit"}
        db_session.add(working)
        db_session.commit()

        first = active_entities_for_project(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="athlete",
            limit=201,
            offset=0,
            world_only=False,
        )
        last = active_entities_for_project(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="athlete",
            limit=201,
            offset=200,
            world_only=False,
        )

    assert len(first) == 201
    assert len(last) == 4
    assert len({entity.id for entity in [*first[:200], *last]}) == 204


def test_branch_checks_surface_archived_uncommitted_entity_overlays(
    db_session: Session,
    project: Project,
) -> None:
    athlete = _entity(project, 1)
    db_session.add(athlete)
    db_session.commit()
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            athlete,
            resource_kind="entity",
            display_name=athlete.canonical_name,
        )
        working.archived_at = utcnow()
        db_session.add(working)
        db_session.commit()

        report = branch_checks(db_session, branch)

    check = next(item for item in report["checks"] if item["name"] == "archived_entity_overlays")
    assert check["status"] == "failed"
    assert check["count"] == 1
    assert check["examples"] == [athlete.canonical_name]


def test_branch_checks_block_a_commit_whose_working_copy_disappeared(
    db_session: Session,
    project: Project,
) -> None:
    athlete = _entity(project, 1)
    db_session.add(athlete)
    db_session.commit()
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            athlete,
            resource_kind="entity",
            display_name=athlete.canonical_name,
        )
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == working.id,
            )
        ).one()
        set_change_staged(
            db_session,
            branch=branch,
            change_id=change.id,
            staged=True,
            actor_id=None,
        )
        commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="edit athlete",
        )
        # Simulate the stale state caused by the old deduplication path.
        db_session.delete(working)
        db_session.commit()

        report = branch_checks(db_session, branch)

    check = next(
        item for item in report["checks"] if item["name"] == "committed_resources_present"
    )
    assert report["ready"] is False
    assert check["status"] == "failed"
    assert check["count"] == 1
    assert check["examples"] == [f"entity: {athlete.canonical_name}"]


def test_branch_checks_require_relationship_changes_with_entity_deletions(
    db_session: Session,
    project: Project,
) -> None:
    prospect = _entity(project, 1)
    organization = _entity(project, 2)
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=prospect.id,
        to_entity_id=organization.id,
        relationship_type="candidacy_for_organization",
        properties={},
        source_locator={"url": "https://example.test/evidence"},
    )
    db_session.add_all([prospect, organization, relationship])
    db_session.commit()
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        record_branch_deletion(
            db_session,
            organization,
            resource_kind="entity",
            display_name=organization.canonical_name,
            extra_details={
                "dedup_keeper_id": str(prospect.id),
                "dedup_keeper_name": prospect.canonical_name,
            },
        )
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == "entity",
            )
        ).one()
        set_change_staged(
            db_session,
            branch=branch,
            change_id=change.id,
            staged=True,
            actor_id=None,
        )
        commit_staged_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="retire organization",
        )
        db_session.commit()

        report = branch_checks(db_session, branch)

    check = next(
        item for item in report["checks"] if item["name"] == "entity_delete_dependencies"
    )
    assert report["ready"] is False
    assert check["status"] == "failed"
    assert check["count"] == 2
    assert check["examples"] == sorted(
        [
            f"{relationship.relationship_type}: {relationship.id}",
            f"keeper: {prospect.canonical_name}",
        ]
    )


def test_discard_uncommitted_restores_main_and_requires_dependent_relationships(
    db_session: Session,
    project: Project,
) -> None:
    athlete = _entity(project, 1)
    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Team One",
        aliases=[],
        properties={},
        mention_count=1,
        source_locator={"url": "https://example.test/team"},
    )
    db_session.add_all([athlete, team])
    db_session.commit()
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            athlete,
            resource_kind="entity",
            display_name=athlete.canonical_name,
        )
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=working.id,
            to_entity_id=team.id,
            relationship_type="member_of",
            source_locator={"url": "https://example.test/roster"},
        )
        db_session.add(relationship)
        db_session.flush()
        relationship_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="relationship",
            resource_id=relationship.id,
            display_name="Athlete 001 member of Team One",
        )
        db_session.commit()
        entity_change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == "entity",
                ProjectBranchChange.resource_id == working.id,
            )
        ).one()
        assert relationship_change is not None
        working_id = working.id
        relationship_id = relationship.id

        with pytest.raises(ValueError, match="uncommitted relationships in the same call"):
            discard_uncommitted_graph_changes(
                db_session,
                branch=branch,
                changes=[entity_change],
            )
        result = discard_uncommitted_graph_changes(
            db_session,
            branch=branch,
            changes=[entity_change, relationship_change],
        )
        db_session.commit()

    assert result == {
        "discarded_changes": 2,
        "discarded_rows": {"entity": 1, "relationship": 1},
    }
    assert db_session.get(Entity, athlete.id) is not None
    assert db_session.get(Entity, working_id) is None
    assert db_session.get(EntityRelationship, relationship_id) is None


def _meeting_held_by_a_run(
    db_session: Session, project: Project, branch: ProjectBranch
) -> tuple[ProjectBranchChange, ProjectBranchChange]:
    """A branch-created meeting and the branch-owned operation run that targets it.

    The run references its target with a RESTRICT foreign key, so the entity
    cannot be deleted while the run row stands.
    """

    definition = operation_type(
        db_session, project, name="edit_meeting", target_entity_type="athlete"
    )
    db_session.commit()
    with selected_branch_scope(branch.id):
        meeting = _entity(project, 1)
        meeting.project_branch_id = branch.id
        db_session.add(meeting)
        db_session.flush()
        run = operation_run(
            db_session,
            project,
            operation_type_id=definition.id,
            target_entity_id=meeting.id,
            status="succeeded",
            project_branch_id=branch.id,
        )
        entity_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="entity",
            resource_id=meeting.id,
            display_name=meeting.canonical_name,
        )
        run_change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="ontology_operation",
            resource_id=run.id,
            display_name="Edit meeting",
        )
        db_session.commit()
    assert entity_change is not None and run_change is not None
    return entity_change, run_change


def test_discard_names_the_uncommitted_run_that_holds_an_entity_by_change_id(
    db_session: Session,
    project: Project,
) -> None:
    """Discarding the entity alone failed the flush and blamed "dependent
    uncommitted graph changes" although none existed, so an agent retried the
    same call in a dozen shapes. The refusal names the run's change id (what
    the next call takes, never the row id); selecting it removes both."""

    branch = _branch(db_session, project)
    entity_change, run_change = _meeting_held_by_a_run(db_session, project, branch)
    meeting_id, run_id = entity_change.resource_id, run_change.resource_id

    with selected_branch_scope(branch.id):
        with pytest.raises(ValueError) as refused:
            discard_uncommitted_graph_changes(db_session, branch=branch, changes=[entity_change])
        message = str(refused.value)
        assert "discard these uncommitted operation runs in the same call" in message
        assert str(run_change.id) in message
        assert str(run_id) not in message

        result = discard_uncommitted_graph_changes(
            db_session, branch=branch, changes=[entity_change, run_change]
        )
        db_session.commit()

    assert result == {
        "discarded_changes": 2,
        "discarded_rows": {"entity": 1, "ontology_operation": 1},
    }
    assert db_session.get(Entity, meeting_id) is None
    assert db_session.get(OntologyOperationRun, run_id) is None


def test_discard_says_a_committed_run_must_be_reverted_first(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    entity_change, run_change = _meeting_held_by_a_run(db_session, project, branch)
    run_change.committed_fingerprint = run_change.after_fingerprint
    db_session.add(run_change)
    db_session.commit()

    with selected_branch_scope(branch.id):
        with pytest.raises(ValueError, match="revert these committed operation runs first"):
            discard_uncommitted_graph_changes(db_session, branch=branch, changes=[entity_change])


def test_discard_refuses_an_operation_type_definition(
    db_session: Session,
    project: Project,
) -> None:
    """The ``ontology_operation`` kind also covers type definitions, which are
    copy-on-write and are undone with revert, not discard."""

    definition = operation_type(db_session, project, name="edit_meeting")
    db_session.commit()
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="ontology_operation",
            resource_id=definition.id,
            display_name="Edit meeting",
        )
        db_session.commit()
        assert change is not None
        with pytest.raises(ValueError, match="operation type definition, not a run"):
            discard_uncommitted_graph_changes(db_session, branch=branch, changes=[change])

