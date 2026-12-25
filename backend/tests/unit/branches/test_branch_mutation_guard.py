"""The branch write rail must fire at the assignment, not at flush.

The flush guard is correct and stays; it is simply the last thing to run. A
merge can promote every resource, or a materialization process every row, and
both die at flush on a write that was illegal from the first statement.
These tests pin the earlier alarm to exactly the flush guard's rule: same
violations, same exemptions, nothing new.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    BranchScopeViolation,
    project_branch_scope,
)
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _main_entity(session: Session, project: Project, name: str = "Acme") -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="company",
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _branch_entity(session: Session, project: Project, branch: ProjectBranch) -> Entity:
    with project_branch_scope(branch.id):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="company",
            canonical_name="Acme (branch copy)",
            properties={},
            project_branch_id=branch.id,
        )
        session.add(entity)
        session.commit()
        session.refresh(entity)
    return entity


def test_mutating_a_main_row_in_branch_scope_fails_at_the_assignment(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    entity = _main_entity(db_session, project)
    with project_branch_scope(branch.id):
        with pytest.raises(BranchScopeViolation) as excinfo:
            entity.canonical_name = "Renamed without a working copy"
    message = str(excinfo.value)
    assert "Main" in message
    assert "Entity.canonical_name" in message
    # The operator has to learn the remedy, not just that they were refused.
    assert "ensure_working_copy" in message
    assert "ensure_branch_entity" in message
    # Nothing reached the unit of work, so the session is still usable.
    assert db_session.get(Entity, entity.id).canonical_name == "Acme"


def test_mutating_another_branchs_row_fails(
    db_session: Session,
    project: Project,
) -> None:
    owner = _branch(db_session, project)
    other = _branch(db_session, project)
    entity = _branch_entity(db_session, project, owner)
    with project_branch_scope(other.id):
        with pytest.raises(BranchScopeViolation) as excinfo:
            entity.canonical_name = "Stolen"
    assert "another branch" in str(excinfo.value)


def test_main_scope_may_mutate_main_rows(db_session: Session, project: Project) -> None:
    entity = _main_entity(db_session, project)
    entity.canonical_name = "Acme Holdings"
    db_session.commit()
    db_session.refresh(entity)
    assert entity.canonical_name == "Acme Holdings"


def test_a_branch_may_mutate_its_own_rows(db_session: Session, project: Project) -> None:
    branch = _branch(db_session, project)
    entity = _branch_entity(db_session, project, branch)
    with project_branch_scope(branch.id):
        entity.canonical_name = "Acme (edited in branch)"
        db_session.commit()
        db_session.refresh(entity)
    assert entity.canonical_name == "Acme (edited in branch)"


def test_loading_and_refreshing_main_rows_in_branch_scope_never_fires(
    db_session: Session,
    project: Project,
) -> None:
    """Populating attributes from the database is not a mutation."""

    entity = _main_entity(db_session, project, name="Loadable")
    branch = _branch(db_session, project)
    entity_id = entity.id
    db_session.expunge(entity)
    with project_branch_scope(branch.id):
        loaded = db_session.exec(
            select(Entity)
            .where(col(Entity.id) == entity_id)
            .execution_options(include_all_project_branches=True)
        ).one()
        assert loaded.canonical_name == "Loadable"
        db_session.expire(loaded)
        # Re-populating every column of a Main row must stay silent.
        assert loaded.canonical_name == "Loadable"
        db_session.refresh(loaded)
        assert loaded.project_branch_id is None


def test_a_pending_row_is_stamped_not_refused(db_session: Session, project: Project) -> None:
    """The flush guard stamps new rows into the scope; the alarm must not
    pre-empt that."""

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="company",
            canonical_name="Created in branch",
            properties={},
        )
        db_session.add(entity)
        # A pending row is still freely assignable before flush.
        entity.canonical_name = "Created in branch, renamed"
        db_session.commit()
        db_session.refresh(entity)
    assert entity.project_branch_id == branch.id


def test_promotion_exemption_lets_a_merge_mutate_main(
    db_session: Session,
    project: Project,
) -> None:
    branch = _branch(db_session, project)
    entity = _main_entity(db_session, project, name="Promotable")
    db_session.info["allow_project_branch_promotion"] = True
    try:
        with project_branch_scope(branch.id):
            entity.canonical_name = "Promoted"
            db_session.commit()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)
    db_session.refresh(entity)
    assert entity.canonical_name == "Promoted"


def test_rebinding_a_row_into_the_current_branch_is_not_refused(
    db_session: Session,
    project: Project,
) -> None:
    """The flush guard judges the post-assignment owner, so an in-place
    rebind into the checked-out branch passes; the alarm must agree."""

    branch = _branch(db_session, project)
    entity = _main_entity(db_session, project, name="Rebindable")
    with project_branch_scope(branch.id):
        entity.project_branch_id = branch.id
        entity.canonical_name = "Rebound"
        db_session.commit()
        db_session.refresh(entity)
    assert entity.project_branch_id == branch.id


def test_a_branch_may_drive_its_own_lifecycle_columns(
    db_session: Session,
    project: Project,
) -> None:
    """``git merge`` runs from inside the branch and flips status on its own
    row. That is a reviewed exemption in the flush guard, so the alarm must
    stay out of its way."""

    branch = _branch(db_session, project)
    with project_branch_scope(branch.id):
        branch.status = "merging"
        db_session.commit()
        db_session.refresh(branch)
    assert branch.status == "merging"
