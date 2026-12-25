"""Reads of a project's relationships reach endpoints in other projects of the tenant."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    persist_effective_memberships,
)
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
)
from backend.modules.ontology.read_models.revision_relationship_rows import (
    canonical_relationship_rows_for_entities,
    canonical_relationship_rows_for_project,
)
from backend.tests.support.cross_project_world import add_entity, build_world, link
from backend.tests.support.merged_entities import merge_into

pytestmark = pytest.mark.integration


def _rows(session: Session, world):
    return canonical_relationship_rows_for_project(
        session, project_id=world.home.id, tenant_id=world.home.tenant_id, limit=50
    )


def test_the_project_read_returns_an_edge_whose_target_is_in_another_project(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = link(db_session, world)

    rows = _rows(db_session, world)

    assert [(r.relationship_id, r.canonical_to_entity_id) for r in rows] == [
        (edge.id, world.team.id)
    ]


def test_the_per_entity_read_returns_the_edge_from_the_foreign_side(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = link(db_session, world)

    by_entity, totals = canonical_relationship_rows_for_entities(
        db_session,
        project_id=world.home.id,
        tenant_id=world.home.tenant_id,
        entity_ids=[world.person.id],
        limit_per_entity=10,
    )

    assert [row.relationship_id for row in by_entity[world.person.id]] == [edge.id]
    assert totals[world.person.id] == 1


def test_the_record_page_names_the_project_of_the_other_record(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = link(db_session, world)

    window = relationship_read_model_window_for_entity(db_session, world.person.id, limit=10)

    assert [
        (row["id"], row["direction"], row["entity_id"], row["entity_project_id"])
        for row in window.rows
    ] == [(str(edge.id), "outgoing", str(world.team.id), str(world.owner.id))]


def test_a_merge_in_the_owning_project_is_followed_on_the_next_read(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    survivor = add_entity(db_session, world.owner, "Hawks (main)", "team")
    edge = link(db_session, world)
    revision = merge_into(db_session, world.owner, survivor, world.team)
    persist_effective_memberships(db_session, revision=revision)
    db_session.commit()

    rows = _rows(db_session, world)

    assert [(r.relationship_id, r.canonical_to_entity_id) for r in rows] == [(edge.id, survivor.id)]


def test_a_deleted_foreign_target_keeps_its_edge(db_session: Session, project, admin_user) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = link(db_session, world)
    world.team.archived_at = utcnow()
    db_session.add(world.team)
    db_session.execute(
        text(
            "INSERT INTO entity_tombstones (tenant_id, entity_id, project_id, reason) "
            "VALUES (:tenant, :entity, :project, 'deleted_with_foreign_links')"
        ),
        {"tenant": world.owner.tenant_id, "entity": world.team.id, "project": world.owner.id},
    )
    db_session.commit()

    assert [r.relationship_id for r in _rows(db_session, world)] == [edge.id]


def test_an_archived_foreign_target_without_a_tombstone_drops_the_edge(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    link(db_session, world)
    world.team.archived_at = utcnow()
    db_session.add(world.team)
    db_session.commit()

    assert _rows(db_session, world) == []


def test_removing_the_type_declaration_does_not_hide_existing_links(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = link(db_session, world)
    db_session.execute(
        text("UPDATE relationship_type_definitions SET to_type_project_id = NULL"),
    )
    db_session.commit()

    assert [row.relationship_id for row in _rows(db_session, world)] == [edge.id]

    from backend.modules.ontology.read_cache.fence import CROSS_PROJECT_REASON, read_fence

    fence = read_fence(db_session, project_id=world.home.id, entity_type=None, relationships=True)
    assert CROSS_PROJECT_REASON in fence.dependent_reasons
