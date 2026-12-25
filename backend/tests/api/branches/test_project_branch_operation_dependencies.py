"""Branch merge coverage for governed operation audit dependencies."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_type_revisions import (
    OntologyOperationTypeRevision,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.operations.type_revisions import record_operation_type_revision
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.stage_state import uncommitted_changes

pytestmark = pytest.mark.integration


def test_merge_promotes_operation_type_required_by_committed_audit(
    db_session: Session,
    project: Project,
) -> None:
    athlete = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name="Remy Delor",
        properties={"ranking": 12},
    )
    db_session.add(athlete)
    db_session.commit()

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ranking operation dependency",
    )
    db_session.add(branch)
    db_session.commit()

    with branch_scope(branch.id):
        operation_type = OntologyOperationTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            name=f"downvote-{uuid.uuid4()}",
            display_name="Downvote athlete",
            target_entity_type="athlete",
        )
        db_session.add(operation_type)
        db_session.flush()
        revision = record_operation_type_revision(db_session, operation_type, actor_id=None)
        assert revision.project_branch_id == branch.id
        working_athlete = ensure_branch_entity(db_session, athlete)
        operation_run = OntologyOperationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            operation_type_id=operation_type.id,
            operation_type_revision_id=revision.id,
            executed_operation_type_revision_id=revision.id,
            target_entity_id=working_athlete.id,
            target_entity_ids=[str(working_athlete.id)],
            status="succeeded",
        )
        db_session.add(operation_run)
        db_session.flush()
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="ontology_operation",
            resource_id=operation_run.id,
            display_name="Remy Delor downvote",
            details={"status": "succeeded"},
        )
        assert change is not None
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
            message="Commit governed vote audit",
        )
        db_session.commit()
        operation_type_id = operation_type.id
        operation_run_id = operation_run.id
        revision_id = revision.id

    merge_run = enqueue_branch_run(
        db_session,
        branch=branch,
        action="merge",
        actor_id=None,
        leave_uncommitted=uncommitted_changes(db_session, branch.id)[0] or None,
    )
    claimed = claim_branch_run(db_session, run_id=merge_run.id)
    assert claimed is not None and claimed.lease_token is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(
        db_session,
        run=claimed,
        lease_token=claimed.lease_token,
        report=report,
    )
    db_session.expire_all()

    merged_run = db_session.get(OntologyOperationRun, operation_run_id)
    assert merged_run is not None
    assert merged_run.project_branch_id is None
    merged_type = db_session.get(OntologyOperationTypeDefinition, operation_type_id)
    assert merged_type is not None
    assert merged_type.project_branch_id is None
    # The type's policy history moved to Main with it, so the promoted run
    # still cites the revision it ran under.
    merged_revision = db_session.get(OntologyOperationTypeRevision, revision_id)
    assert merged_revision is not None
    assert merged_revision.project_branch_id is None
    assert merged_run.operation_type_revision_id == revision_id
    assert merged_run.executed_operation_type_revision_id == revision_id
