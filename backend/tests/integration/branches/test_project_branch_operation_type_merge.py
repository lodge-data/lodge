"""Operation type definitions promote through the project branch lifecycle."""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.type_revisions import (
    latest_operation_type_revision,
    record_operation_type_revision,
)
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    set_change_staged,
)
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    record_working_copy_change,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)

pytestmark = pytest.mark.integration


def test_merge_updates_an_existing_operation_type_definition(
    db_session: Session,
    project: Project,
) -> None:
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="move_athlete_up",
        display_name="Move athlete up",
        target_entity_type="athlete_ranking",
        parameter_schema={},
        effect_schema={},
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Atomic ranking operations",
    )
    db_session.add_all([operation_type, branch])
    db_session.commit()
    record_operation_type_revision(db_session, operation_type, actor_id=None)
    db_session.commit()

    with project_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session,
            operation_type,
            resource_kind="ontology_operation",
            display_name=operation_type.display_name,
        )
        working.effect_schema = {
            "version": 1,
            "effects": [
                {
                    "kind": "swap_entity_properties",
                    "entity_ref": "param:neighbor_entity_id",
                    "properties": ["rank_position"],
                }
            ],
        }
        db_session.add(working)
        record_working_copy_change(
            db_session,
            working,
            resource_kind="ontology_operation",
            display_name=working.display_name,
        )
        db_session.flush()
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
            message="Use an atomic ranking swap",
        )
        db_session.commit()

    merge_run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
    claimed = claim_branch_run(db_session, run_id=merge_run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(
        db_session,
        run=claimed,
        lease_token=claimed.lease_token,
        report=report,
    )

    db_session.refresh(operation_type)
    assert operation_type.effect_schema["effects"][0]["kind"] == "swap_entity_properties"
    # The merge edited Main's type in place, and its history records the
    # definition Main's runs now execute under.
    latest = latest_operation_type_revision(db_session, operation_type.id)
    assert latest is not None
    assert latest.revision == 2
    assert latest.project_branch_id is None
    assert latest.definition["effect_schema"] == operation_type.effect_schema
