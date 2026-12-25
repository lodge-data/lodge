"""Branch relationships resolve working-copy endpoints without committing the node edit."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_checks import branch_checks
from backend.modules.project_branches.branch_conflicts import relationship_conflicts
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    revert_committed_changes,
    set_change_staged,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    logical_resource_ids_for_branch,
    record_working_copy_change,
)
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run
from backend.modules.project_branches.stage_state import uncommitted_changes

pytestmark = pytest.mark.unit


def _branch(db_session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    return branch


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person" if name == "Athlete" else "research_case",
        canonical_name=name,
        properties={},
        source_locator={"url": f"https://example.test/{name.lower()}"},
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def _commit_only_relationship(
    db_session: Session,
    branch: ProjectBranch,
    relationship_id: uuid.UUID,
) -> ProjectBranchCommit:
    change = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch.id,
            ProjectBranchChange.resource_kind == "relationship",
            ProjectBranchChange.resource_id == relationship_id,
        )
    ).one()
    set_change_staged(
        db_session,
        branch=branch,
        change_id=change.id,
        staged=True,
        actor_id=None,
    )
    return commit_staged_changes(
        db_session,
        branch=branch,
        actor_id=None,
        message="Commit relationship without case overlay",
    )


def test_created_relationship_can_commit_and_promote_without_entity_overlay(
    db_session: Session,
    project: Project,
) -> None:
    athlete = _entity(db_session, project, "Athlete")
    research_case = _entity(db_session, project, "Research Case")
    branch = _branch(db_session, project, "relationship-only")

    with selected_branch_scope(branch.id):
        working_case = ensure_working_copy(
            db_session,
            research_case,
            resource_kind="entity",
            display_name=research_case.canonical_name,
        )
        working_case.properties = {"uncommitted": "draft"}
        record_working_copy_change(
            db_session,
            working_case,
            resource_kind="entity",
            display_name=working_case.canonical_name,
        )
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=athlete.id,
            to_entity_id=working_case.id,
            relationship_type="has_research_case",
            properties={},
            source_locator={"url": "https://example.test/evidence"},
        )
        db_session.add(relationship)
        db_session.flush()
        athlete_id = athlete.id
        research_case_id = research_case.id
        working_case_id = working_case.id
        relationship_id = relationship.id
        _commit_only_relationship(db_session, branch, relationship.id)
        db_session.commit()

        assert logical_resource_ids_for_branch(
            db_session,
            branch_id=branch.id,
            project_id=project.id,
            resource_kind="entity",
            resource_ids={working_case_id},
        ) == {working_case_id: research_case_id}
        checks = branch_checks(db_session, branch)
        assert [
            check["name"] for check in checks["checks"] if check["status"] != "passed"
        ] == ["all_changes_committed"]
        assert checks["committed_count"] == 1

        run = enqueue_branch_run(
            db_session,
            branch=branch,
            action="merge",
            actor_id=None,
            leave_uncommitted=uncommitted_changes(db_session, branch.id)[0] or None,
        )
        db_session.commit()
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(db_session, run=claimed)
        assert report["promoted"]["relationship"] == 1
        assert report["skipped_already_in_main"] == []

    promoted = db_session.exec(
        select(EntityRelationship)
        .where(EntityRelationship.id == relationship_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert is_main_owned(promoted, db_session)
    assert promoted.from_entity_id == athlete_id
    assert promoted.to_entity_id == research_case_id
    db_session.refresh(research_case)
    assert research_case.properties == {}


def test_updated_relationship_promotes_main_endpoint_for_uncommitted_entity_copy(
    db_session: Session,
    project: Project,
) -> None:
    athlete = _entity(db_session, project, "Athlete")
    research_case = _entity(db_session, project, "Research Case")
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=athlete.id,
        to_entity_id=research_case.id,
        relationship_type="has_research_case",
        properties={"status": "draft"},
        source_locator={"url": "https://example.test/evidence"},
    )
    db_session.add(relationship)
    db_session.commit()
    db_session.refresh(relationship)
    branch = _branch(db_session, project, "relationship-update-only")

    with selected_branch_scope(branch.id):
        working_case = ensure_working_copy(
            db_session,
            research_case,
            resource_kind="entity",
            display_name=research_case.canonical_name,
        )
        working_relationship = ensure_working_copy(
            db_session,
            relationship,
            resource_kind="relationship",
            display_name=relationship.relationship_type,
        )
        working_relationship.to_entity_id = working_case.id
        working_relationship.properties = {"status": "terminal"}
        db_session.add(working_relationship)
        record_working_copy_change(
            db_session,
            working_relationship,
            resource_kind="relationship",
            display_name=working_relationship.relationship_type,
        )
        db_session.flush()
        _commit_only_relationship(db_session, branch, working_relationship.id)
        db_session.commit()

        conflicts = relationship_conflicts(db_session, branch, [working_relationship])
        assert not any(conflict.auto_skippable for conflict in conflicts), (
            "A changed relationship must not be discarded as already in Main"
        )

        run = enqueue_branch_run(
            db_session,
            branch=branch,
            action="merge",
            actor_id=None,
            leave_uncommitted=uncommitted_changes(db_session, branch.id)[0] or None,
        )
        db_session.commit()
        claimed = claim_branch_run(db_session, run_id=run.id)
        assert claimed is not None
        report = execute_branch_run(db_session, run=claimed)
        assert report["promoted"]["relationship"] == 1
        assert report["skipped_already_in_main"] == []

    db_session.refresh(relationship)
    assert relationship.to_entity_id == research_case.id
    assert relationship.properties == {"status": "terminal"}


@pytest.mark.parametrize("same_evidence", [False, True])
def test_duplicate_detection_resolves_uncommitted_entity_copy_endpoint(
    db_session: Session,
    project: Project,
    same_evidence: bool,
) -> None:
    athlete = _entity(db_session, project, "Athlete")
    research_case = _entity(db_session, project, "Research Case")
    main_relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=athlete.id,
        to_entity_id=research_case.id,
        relationship_type="has_research_case",
        properties={},
        source_locator={"url": "https://example.test/main-evidence"},
    )
    db_session.add(main_relationship)
    db_session.commit()
    branch = _branch(db_session, project, "relationship-duplicate")

    with selected_branch_scope(branch.id):
        working_case = ensure_working_copy(
            db_session,
            research_case,
            resource_kind="entity",
            display_name=research_case.canonical_name,
        )
        duplicate = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=athlete.id,
            to_entity_id=working_case.id,
            relationship_type="has_research_case",
            properties={},
            source_locator={
                "url": "https://example.test/main-evidence"
                if same_evidence
                else "https://example.test/branch-evidence"
            },
        )
        db_session.add(duplicate)
        db_session.flush()

        conflicts = relationship_conflicts(db_session, branch, [duplicate])

    assert len(conflicts) == int(same_evidence)
    if same_evidence:
        assert conflicts[0].resource_id == duplicate.id
        assert conflicts[0].auto_skippable is True


def test_reverting_legacy_entity_overlay_leaves_relationship_commit_mergeable(
    db_session: Session,
    project: Project,
) -> None:
    athlete = _entity(db_session, project, "Athlete")
    research_case = _entity(db_session, project, "Research Case")
    branch = _branch(db_session, project, "revert-diverged-overlay")

    with selected_branch_scope(branch.id):
        working_case = ensure_working_copy(
            db_session,
            research_case,
            resource_kind="entity",
            display_name=research_case.canonical_name,
        )
        relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=athlete.id,
            to_entity_id=working_case.id,
            relationship_type="has_research_case",
            properties={},
            source_locator={"url": "https://example.test/evidence"},
        )
        db_session.add(relationship)
        db_session.flush()
        changes = db_session.exec(
            select(ProjectBranchChange).where(ProjectBranchChange.branch_id == branch.id)
        ).all()
        for change in changes:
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
            message="Commit case overlay and relationship",
        )
        db_session.commit()

    research_case.properties = {"main": "advanced"}
    db_session.add(research_case)
    db_session.commit()
    assert branch_checks(db_session, branch)["ready"] is False

    with selected_branch_scope(branch.id):
        entity_change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == "entity",
            )
        ).one()
        revert_committed_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Drop superseded case overlay",
            changes=[entity_change],
        )
        db_session.commit()

        checks = branch_checks(db_session, branch)

    assert [
        check["name"] for check in checks["checks"] if check["status"] != "passed"
    ] == ["all_changes_committed"]
    assert checks["committed_count"] == 1
