"""The manual relationship route refuses a foreign endpoint its caller cannot read.

``POST /api/ontology/relationships`` may link an entity of another project of the
tenant. The caller is an editor of the linking project. When the caller cannot
read the foreign entity, because they are not a member of its project or because
the entity carries a read requirement they do not hold, the refusal is
byte-for-byte the response a random id gets, and nothing is written.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.support.cross_project_world import TYPE_NAME, World, build_world
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _editor_world(session: Session, project: Project, user: User) -> tuple[World, dict]:
    """``user`` edits ``project``; the target team belongs to another project."""
    world = build_world(session, project, project.owner_id)
    user.tenant_id = project.tenant_id
    session.add(user)
    session.flush()
    add_member(
        session, project_id=project.id, user_id=user.id, role="editor", added_by=project.owner_id
    )
    session.commit()
    # Detached, so a later read requirement cannot expire the ids the test sends.
    for entity in (world.person, world.team):
        session.refresh(entity)
        session.expunge(entity)
    return world, {"Authorization": f"Bearer {_token_for(user)}"}


def _link(client: TestClient, headers: dict, world: World, target: uuid.UUID):
    return client.post(
        "/api/ontology/relationships",
        json={
            "project_id": str(world.home.id),
            "from_entity_id": str(world.person.id),
            "to_entity_id": str(target),
            "relationship_type": TYPE_NAME,
        },
        headers=headers,
    )


def _linked(session: Session, world: World) -> list[EntityRelationship]:
    session.expire_all()
    with owner_role(session):
        return list(
            session.exec(
                select(EntityRelationship).where(
                    col(EntityRelationship.to_entity_id) == world.team.id
                )
            ).all()
        )


def _assert_refused_as_missing(client: TestClient, headers: dict, world: World, db_session):
    missing = _link(client, headers, world, uuid.uuid4())
    assert missing.status_code == 422, missing.text
    response = _link(client, headers, world, world.team.id)
    assert response.status_code == missing.status_code, response.text
    assert response.json() == missing.json(), "the refusal must not reveal why"
    assert _linked(db_session, world) == []


def test_a_caller_outside_the_owner_project_is_refused_as_missing(
    client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    world, headers = _editor_world(db_session, project, normal_user)

    _assert_refused_as_missing(client, headers, world, db_session)


def test_a_foreign_entity_the_read_withholds_is_refused_until_granted(
    client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    world, headers = _editor_world(db_session, project, normal_user)
    add_member(
        db_session,
        project_id=world.owner.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    sealing = define_dimension(db_session, world.owner, "sealing", ["sealed"])
    restrict_record(db_session, sealing, "entities", world.team.id, "sealed")
    db_session.commit()
    read = client.get(f"/api/ontology/entities/{world.team.id}", headers=headers)
    assert read.status_code == 404, "the GET path is the baseline and must hide the entity"

    _assert_refused_as_missing(client, headers, world, db_session)

    # Control: the grant alone turns the same request into a link.
    grant_principal(db_session, sealing, AccessPrincipal("user", str(normal_user.id)), "sealed")
    db_session.commit()
    allowed = _link(client, headers, world, world.team.id)
    assert allowed.status_code == 201, allowed.text
    [edge] = _linked(db_session, world)
    assert edge.project_id == world.home.id
    assert edge.to_entity_project_id == world.owner.id
