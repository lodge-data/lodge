"""A link to a record another project archived keeps working; only new links are refused.

The edge stamp trigger refuses a new edge, or a changed endpoint, that attaches to
an archived entity of another project. An edit that keeps the endpoints, and a
branch's working copy of a Main edge that already links the record, go through.
A same-project target never costs the materialization guard a query.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.ontology.operations.object_state import ensure_branch_relationship
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.modules.ontology.tabular_mapping.materialization.foreign_target_guard import (
    skips_archived_foreign_target,
)
from backend.tests.support.branch_main_writes import new_branch, projection_envelope
from backend.tests.support.cross_project_world import TYPE_NAME, add_entity, build_world

pytestmark = pytest.mark.integration


def _link(session: Session, world, target=None) -> EntityRelationship:
    edge = create_relationship(
        session,
        world.home.id,
        world.person.id,
        (target or world.team).id,
        TYPE_NAME,
        projection_envelope=projection_envelope(session, world.home),
    )
    session.commit()
    return edge


def _archive(session: Session, entity_id) -> None:
    session.execute(
        text("UPDATE entities SET archived_at = now() WHERE id = :id"), {"id": entity_id}
    )
    session.commit()


def test_an_edit_that_keeps_the_endpoints_survives_an_archived_foreign_target(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = _link(db_session, world)
    _archive(db_session, world.team.id)

    db_session.execute(
        text(
            'UPDATE entity_relationships SET properties = \'{"note": "kept"}\', '
            "relationship_type = relationship_type WHERE id = :id"
        ),
        {"id": edge.id},
    )
    db_session.commit()

    db_session.expire_all()
    kept = db_session.get(EntityRelationship, edge.id)
    assert kept is not None
    assert kept.properties == {"note": "kept"}
    assert kept.to_entity_project_id == world.owner.id


def test_moving_an_endpoint_onto_an_archived_foreign_entity_is_refused(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    retired = add_entity(db_session, world.owner, "Eagles", "team")
    db_session.commit()
    edge = _link(db_session, world)
    _archive(db_session, retired.id)

    with pytest.raises(DBAPIError, match="relationship endpoint is archived"):
        with db_session.begin_nested():
            db_session.execute(
                text("UPDATE entity_relationships SET to_entity_id = :to WHERE id = :id"),
                {"id": edge.id, "to": retired.id},
            )
    db_session.rollback()


def test_a_branch_working_copy_of_a_link_to_an_archived_foreign_target_succeeds(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = _link(db_session, world)
    _archive(db_session, world.team.id)
    branch = new_branch(db_session, world.home)

    with selected_branch_scope(branch.id):
        main_edge = db_session.get(EntityRelationship, edge.id)
        assert main_edge is not None
        copy = ensure_branch_relationship(db_session, main_edge)
        db_session.flush()
        copy_id = copy.id
        db_session.commit()

    stored = db_session.execute(
        text(
            "SELECT project_branch_id, to_entity_id, to_entity_project_id "
            "FROM entity_relationships WHERE id = :id"
        ),
        {"id": copy_id},
    ).one()
    assert tuple(stored) == (branch.id, world.team.id, world.owner.id)


def test_a_new_branch_link_to_an_archived_foreign_target_is_refused(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _archive(db_session, world.team.id)
    branch = new_branch(db_session, world.home)

    with selected_branch_scope(branch.id), pytest.raises(ProjectionContractError, match="archived"):
        _link(db_session, world)
    db_session.rollback()


def test_a_same_project_target_costs_the_guard_no_query(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    home_id, person_id, person = world.home.id, world.person.id, world.person
    assert person.project_id == home_id
    statements: list[str] = []

    def _record(_conn, _cursor, statement, *_args) -> None:
        statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", _record)
    try:
        skipped = skips_archived_foreign_target(
            db_session,
            project_id=home_id,
            source_id=person_id,
            target=person,
            relationship_type=TYPE_NAME,
            relationship_cache={},
        )
    finally:
        event.remove(bind, "before_cursor_execute", _record)

    assert skipped is False
    assert statements == []
