"""Branch behaviours that must match git so no work is lost or hidden.

Each test pins one place where Lodge once diverged from git: writes landing on
a branch mid-merge, deleting uncommitted work without confirmation, and a new
table silently dropped because Main held identical content under another name.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branch_conflicts import (
    ALREADY_IN_MAIN,
    CONTENT_IN_MAIN,
    table_conflicts,
)
from backend.modules.project_branches.branches import enqueue_branch_run

pytestmark = pytest.mark.integration


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"git semantics {uuid.uuid4().hex[:8]}",
    )
    session.add(branch)
    session.commit()
    return branch


def _entity(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name=name,
        aliases=[],
        properties={},
        source_locator={"url": f"https://example.test/{name}"},
    )


def _table(project: Project, name: str, content_hash: str) -> DataTable:
    return DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex[:12]}",
        columns=[{"name": "team", "type": "text"}],
        row_count=1,
        content_hash=content_hash,
        source_filename=f"{name}.csv",
    )


def test_a_branch_takes_no_writes_while_a_run_holds_it(
    db_session: Session, project: Project
) -> None:
    branch = _branch(db_session, project)
    branch.status = "merging"
    db_session.add(branch)
    db_session.commit()

    with selected_branch_scope(branch.id), pytest.raises(BranchScopeViolation, match="merging"):
        db_session.add(_entity(project, "Oregon"))
        db_session.flush()
    db_session.rollback()


def test_an_active_branch_takes_writes(db_session: Session, project: Project) -> None:
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        entity = _entity(project, "Montana")
        db_session.add(entity)
        db_session.commit()
        label = entity.project_branch_id

    assert label == branch.id


def test_deleting_uncommitted_work_needs_confirmation(
    db_session: Session, project: Project
) -> None:
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        db_session.add(_entity(project, "Oregon"))
        db_session.commit()

    with pytest.raises(ValueError, match="1 uncommitted change"):
        enqueue_branch_run(db_session, branch=branch, action="delete", actor_id=None)
    db_session.rollback()
    run = enqueue_branch_run(
        db_session, branch=branch, action="delete", actor_id=None, confirm_committed=True
    )

    assert run.action == "delete"


def test_identical_content_under_the_same_name_is_already_in_main(
    db_session: Session, project: Project
) -> None:
    db_session.add(_table(project, "Q2 forecast", "hash-q2"))
    db_session.commit()
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        copy = _table(project, "Q2 forecast", "hash-q2")
        db_session.add(copy)
        db_session.commit()
        conflicts = table_conflicts(db_session, branch, [copy])

    assert [conflict.reason for conflict in conflicts] == [ALREADY_IN_MAIN]


def test_a_new_table_with_content_main_holds_blocks_instead_of_vanishing(
    db_session: Session, project: Project
) -> None:
    db_session.add(_table(project, "Q2 forecast", "hash-shared"))
    db_session.commit()
    branch = _branch(db_session, project)
    with selected_branch_scope(branch.id):
        new = _table(project, "Q3 forecast", "hash-shared")
        db_session.add(new)
        db_session.commit()
        conflicts = table_conflicts(db_session, branch, [new])

    assert [conflict.reason for conflict in conflicts] == [CONTENT_IN_MAIN]
    assert "'Q2 forecast'" in conflicts[0].detail
