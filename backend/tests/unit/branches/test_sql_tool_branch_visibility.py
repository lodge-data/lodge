"""The SQL tool must not show ids the write tools cannot resolve.

The agent reads an entity id out of ``ontology_entities`` and hands it to a
write tool. Those writers are ORM-backed and branch-scoped by a select hook,
so a view that ignored the ambient branch listed rows the writer could not
see, and the write came back as
``state_assignments[0].entity_id is not an entity in this project`` for an id
the agent had just read from the very same session.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.agent.project_sql_relations import _branch_visibility_sql
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _branch(session: Session, project: Project, name: str) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        clock_at=utcnow(),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _main_entity(session: Session, project: Project, name: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="company",
        canonical_name=name,
        properties={},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def test_on_main_the_predicate_hides_branch_rows() -> None:
    assert _branch_visibility_sql("e", "entity") == "AND e.project_branch_id IS NULL"


def test_inside_a_branch_the_predicate_admits_branch_and_unforked_main() -> None:
    scope = uuid.uuid4()
    with project_branch_scope(scope):
        sql = _branch_visibility_sql("e", "entity")
    assert f"e.project_branch_id = '{scope}'::uuid" in sql
    assert "project_branch_changes" in sql
    assert "c.logical_resource_id = e.id" in sql


def test_a_branch_scoped_read_returns_only_what_the_writer_can_resolve(
    db_session: Session, project: Project
) -> None:
    """The end-to-end contract, against real rows.

    An entity that belongs to another branch must not appear, because the
    branch-scoped writer would refuse the id it yielded.
    """
    project_id = project.id
    branch_id = _branch(db_session, project, "sql-visibility").id
    other_id = _branch(db_session, project, "sql-visibility-other").id
    visible_id = _main_entity(db_session, project, "Visible On Main").id

    # Ids captured before the move: once the row belongs to another branch the
    # ORM can no longer refresh it from this scope.
    other_owned_id = _main_entity(db_session, project, "Owned By Another Branch").id
    db_session.execute(
        text("UPDATE entities SET project_branch_id = :b WHERE id = :i"),
        {"b": other_id, "i": other_owned_id},
    )
    db_session.commit()

    with project_branch_scope(branch_id):
        predicate = _branch_visibility_sql("e", "entity")
        rows = db_session.execute(
            text(
                "SELECT e.id FROM entities e "
                "WHERE e.project_id = :p AND e.archived_at IS NULL " + predicate
            ),
            {"p": project_id},
        ).all()

    found = {r[0] for r in rows}
    assert visible_id in found, "an unforked Main row must stay visible in a branch"
    assert other_owned_id not in found, "another branch's row leaked into this one"
