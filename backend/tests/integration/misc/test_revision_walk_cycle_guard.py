"""A corrupt parent link cannot turn a revision walk into an endless query.

A revision's parent is always numbered below it, and the recursive walks only
step to a lower ``revision_number``. Without that, two revisions naming each
other as parents would make ``WITH RECURSIVE ... UNION ALL`` run until a
statement timeout stopped it, and signed-in reads have none.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution_graph import EntityGraphRevision
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.revisions.merged_members import (
    resolution_merged_member_ids,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)

pytestmark = pytest.mark.integration


def _cyclic_revisions(db_session: Session, project: Project) -> tuple[EntityGraphRevision, ...]:
    older = EntityGraphRevision(
        tenant_id=project.tenant_id, project_id=project.id, revision_number=1
    )
    db_session.add(older)
    db_session.flush()
    newer = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=2,
        parent_revision_id=older.id,
        status="active",
    )
    db_session.add(newer)
    db_session.flush()
    # The corruption: the older revision now names its own child as parent.
    older.parent_revision_id = newer.id
    db_session.add(older)
    db_session.flush()
    return older, newer


def test_the_membership_walk_ends_on_a_parent_cycle(db_session: Session, project: Project) -> None:
    _older, newer = _cyclic_revisions(db_session, project)
    db_session.execute(text("SET LOCAL statement_timeout = '5s'"))

    chain = db_session.execute(
        text(f"WITH RECURSIVE {effective_revision_membership_cte()} SELECT id FROM revision_chain"),
        {"active_revision_id": newer.id},
    ).all()

    assert len(chain) == 2


def test_the_merged_member_walk_ends_on_a_parent_cycle(
    db_session: Session, project: Project
) -> None:
    _cyclic_revisions(db_session, project)
    db_session.execute(text("SET LOCAL statement_timeout = '5s'"))

    merged = resolution_merged_member_ids(
        db_session, project_ids=[project.id], entity_ids=[uuid.uuid4()]
    )

    assert merged == set()
