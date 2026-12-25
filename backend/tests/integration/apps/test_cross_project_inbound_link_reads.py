"""A record's reads include the links other projects store into it.

``build_world`` gives a linking project (``home``) whose relationship type
targets the ``owner`` project's teams. The edge is stored in ``home``; these
tests read it from the owner's side, the record it points at.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
)
from backend.modules.ontology.read_models.foreign_endpoints_sql import FOREIGN_PROJECTS_CTE
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_rows_for_entities,
    canonical_relationship_rows_for_project,
)
from backend.tests.support.cross_project_world import add_entity, build_world, link
from backend.tests.support.merged_entities import merge_into

pytestmark = pytest.mark.integration


def _team_rows(session: Session, world, *, operation="read"):
    return canonical_relationship_rows_for_entities(
        session,
        project_id=world.owner.id,
        tenant_id=world.owner.tenant_id,
        entity_ids=[world.team.id],
        limit_per_entity=10,
        operation=operation,
    )


def test_the_target_record_page_shows_the_link_stored_in_the_other_project(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = link(db_session, world)

    window = relationship_read_model_window_for_entity(db_session, world.team.id, limit=10)

    assert [
        (row["id"], row["direction"], row["entity_id"], row["entity_project_id"])
        for row in window.rows
    ] == [(str(edge.id), "incoming", str(world.person.id), str(world.home.id))]
    assert window.total == 1


def test_the_target_entity_window_counts_the_inbound_link(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = link(db_session, world)

    by_entity, totals = _team_rows(db_session, world)

    assert [row.relationship_id for row in by_entity[world.team.id]] == [edge.id]
    assert totals[world.team.id] == 1


def test_a_merge_in_the_linking_project_is_followed_from_the_target(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    survivor = add_entity(db_session, world.home, "Pat (main)", "person")
    edge = link(db_session, world)
    revision = merge_into(db_session, world.home, survivor, world.person)
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()

    by_entity, _ = _team_rows(db_session, world)

    assert [(r.relationship_id, r.canonical_from_entity_id) for r in by_entity[world.team.id]] == [
        (edge.id, survivor.id)
    ]


def test_a_non_read_operation_leaves_the_inbound_link_out(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    link(db_session, world)

    by_entity, totals = _team_rows(db_session, world, operation="export")

    assert (by_entity, totals) == ({}, {})


def test_the_target_project_list_keeps_only_its_own_edges(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    link(db_session, world)

    rows = canonical_relationship_rows_for_project(
        db_session, project_id=world.owner.id, tenant_id=world.owner.tenant_id, limit=50
    )

    assert rows == []


def test_the_target_project_lists_the_linking_project_as_foreign(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    link(db_session, world)

    listed = db_session.execute(
        text(f"WITH {FOREIGN_PROJECTS_CTE} SELECT ARRAY(SELECT project_id FROM foreign_projects)"),
        {"project_id": world.owner.id},
    ).scalar_one()

    assert listed == [world.home.id]
