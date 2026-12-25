"""A branch-created action type and a run of it merge in either order.

Promoting a run brings the action type it cites to Main first. The type's
own committed change may come after that run's in the same merge, and must
then find the type already promoted rather than fail the merge.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.merge_entries import MergeCommitEntry
from backend.modules.project_branches.merge_resources import promote_change
from backend.tests.integration.branches.branch_merge_helpers import graph_entity, new_branch, raw_label


def _entry(resource_id: uuid.UUID, name: str, change_type: str = "created") -> MergeCommitEntry:
    return MergeCommitEntry(
        id=uuid.uuid4(),
        resource_kind="ontology_operation",
        resource_id=resource_id,
        logical_resource_id=resource_id,
        display_name=name,
        change_type=change_type,
        fingerprint="",
    )


@pytest.mark.integration
@pytest.mark.parametrize("run_first", [True, False])
@pytest.mark.parametrize("type_change", ["created", "updated"])
def test_action_type_and_its_run_promote_in_either_order(
    db_session: Session, project: Project, run_first: bool, type_change: str
) -> None:
    target = graph_entity(project, "Lead")
    db_session.add(target)
    db_session.commit()
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        operation = OntologyOperationTypeDefinition(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="record_check_" + uuid.uuid4().hex[:8],
            display_name="Record check",
            target_entity_type=target.entity_type,
            project_branch_id=branch.id,
        )
        db_session.add(operation)
        db_session.flush()
        run = OntologyOperationRun(
            project_id=project.id,
            tenant_id=project.tenant_id,
            operation_type_id=operation.id,
            target_entity_id=target.id,
            project_branch_id=branch.id,
            status="succeeded",
        )
        db_session.add(run)
        db_session.commit()
        operation_id, run_id = operation.id, run.id

    entries = [
        _entry(run_id, "Record check run"),
        _entry(operation_id, "Record check", type_change),
    ]
    db_session.info["allow_project_branch_promotion"] = True
    try:
        for entry in entries if run_first else reversed(entries):
            promote_change(db_session, branch, entry, committed_entity_ids=set())
            db_session.flush()
        db_session.commit()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)

    assert raw_label(db_session, "ontology_operation_type_definitions", operation_id) is None
    assert raw_label(db_session, "ontology_operation_runs", run_id) is None
