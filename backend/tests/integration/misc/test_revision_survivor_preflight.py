"""A draft whose survivor was hard-deleted refuses to activate instead of dropping the merge."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_INACTIVE,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.modules.ontology.identity_resolution.types import IdentityResolutionError
from backend.tests.unit.access.test_revision_effective_membership_store import (
    _entities,
    _member,
    _revision,
)

pytestmark = pytest.mark.integration


def _draft_with_deleted_survivor(db_session: Session, project: Project, members: int):
    survivor, *merged = _entities(db_session, project, members + 1)
    draft = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    for member in merged:
        _member(db_session, project, draft, canonical=survivor, member=member)
    db_session.commit()
    # The draft is not active, so nothing in the active chain points at the survivor.
    survivor_id, draft_id = survivor.id, draft.id
    tombstone_entities(db_session, [survivor_id], reason=TombstoneReason.BRANCH_PURGED)
    db_session.execute(text("DELETE FROM entities WHERE id = :id"), {"id": survivor_id})
    db_session.commit()
    return draft_id, sorted(str(member.id) for member in merged)


def test_activation_refuses_a_draft_whose_survivor_was_deleted_and_changes_nothing(
    db_session: Session, project: Project
) -> None:
    draft_id, merged = _draft_with_deleted_survivor(db_session, project, 12)
    tenant_id, project_id = project.tenant_id, project.id
    before = db_session.execute(
        text("SELECT member_entity_id, canonical_entity_id FROM entity_graph_revision_memberships")
    ).all()

    with pytest.raises(IdentityResolutionError) as refused:
        ir.activate_entity_graph_revision(db_session, revision_id=draft_id, tenant_id=tenant_id)
    db_session.rollback()

    message = str(refused.value)
    assert "merges 12 member(s)" in message
    assert "deleted after the draft was compiled" in message and "Recompile" in message
    assert merged[0] in message and "and 2 more" in message
    assert merged[10] not in message
    row = db_session.execute(
        text("SELECT status, activated_at FROM entity_graph_revisions WHERE id = :id"),
        {"id": draft_id},
    ).one()
    assert (row.status, row.activated_at) == (GRAPH_REVISION_INACTIVE, None)
    project_row = db_session.execute(
        text("SELECT active_entity_graph_revision_id FROM projects WHERE id = :id"),
        {"id": project_id},
    ).scalar_one()
    assert project_row is None
    assert (
        db_session.execute(
            text(
                "SELECT member_entity_id, canonical_entity_id "
                "FROM entity_graph_revision_memberships"
            )
        ).all()
        == before
    )
    assert db_session.query(EntityGraphRevisionMembership).count() == 12


def test_a_draft_with_surviving_canonicals_still_activates(
    db_session: Session, project: Project
) -> None:
    survivor, member = _entities(db_session, project, 2)
    draft = _revision(db_session, project, 1, GRAPH_REVISION_INACTIVE)
    _member(db_session, project, draft, canonical=survivor, member=member)
    db_session.commit()

    activated = ir.activate_entity_graph_revision(
        db_session, revision_id=draft.id, tenant_id=project.tenant_id
    )

    assert activated.status == "active"


def test_the_check_reads_one_revision_through_its_index(
    db_session: Session, project: Project
) -> None:
    draft_id, _ = _draft_with_deleted_survivor(db_session, project, 3)
    db_session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = json.dumps(
        db_session.execute(
            text(
                "EXPLAIN (FORMAT JSON) SELECT member_entity_id, count(*) OVER () "
                "FROM entity_graph_revision_memberships WHERE revision_id = :r "
                "AND membership_status = 'merged' AND canonical_entity_id IS NULL "
                "ORDER BY member_entity_id LIMIT 10"
            ),
            {"r": draft_id},
        ).scalar_one()
    )
    assert "Seq Scan" not in plan
    assert "revision" in plan and "Index" in plan
