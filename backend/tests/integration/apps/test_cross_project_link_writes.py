"""A relationship belongs to the writing project and may reach another project of its tenant."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.access.users import User
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.contracts.access.project_key_helpers import ALL_PUBLIC_SCOPES, issue_key
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import (
    TYPE_NAME,
    add_entity,
    add_project,
    add_type,
    build_world,
)
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_record,
)

pytestmark = pytest.mark.integration


def _link(session: Session, world, **kwargs):
    return create_relationship(
        session,
        world.home.id,
        kwargs.pop("from_id", world.person.id),
        kwargs.pop("to_id", world.team.id),
        kwargs.pop("relationship_type", TYPE_NAME),
        projection_envelope=projection_envelope(session, world.home),
    )


def test_a_writer_links_into_another_project_of_the_same_tenant(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)

    edge = _link(db_session, world)
    db_session.commit()
    db_session.refresh(edge)

    assert edge.project_id == world.home.id
    assert edge.from_entity_project_id is None
    assert edge.to_entity_project_id == world.owner.id


def test_the_link_writes_nothing_in_the_owning_project(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    before = db_session.execute(
        text("SELECT updated_at FROM entities WHERE id = :id"), {"id": world.team.id}
    ).scalar_one()

    _link(db_session, world)
    db_session.commit()

    assert (
        db_session.execute(
            text("SELECT count(*) FROM entity_relationships WHERE project_id = :id"),
            {"id": world.owner.id},
        ).scalar_one()
        == 0
    )
    assert (
        db_session.execute(
            text("SELECT updated_at FROM entities WHERE id = :id"), {"id": world.team.id}
        ).scalar_one()
        == before
    )


def test_a_type_that_does_not_declare_the_project_cannot_link_to_it(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    add_type(db_session, project, name="undeclared")
    db_session.commit()

    with pytest.raises(ProjectionContractError, match="does not declare the project"):
        _link(db_session, world, relationship_type="undeclared")


def test_a_declared_foreign_side_cannot_use_a_local_entity(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    local_team = add_entity(db_session, project, "Local team", "team")
    db_session.commit()

    with pytest.raises(ProjectionContractError, match="does not declare the project"):
        _link(db_session, world, to_id=local_team.id)


def test_an_undefined_type_cannot_link_across_projects(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)

    with pytest.raises(ProjectionContractError, match="not defined in this project"):
        _link(db_session, world, relationship_type="never_defined")


def test_another_tenants_entity_is_refused(
    db_session: Session, project, admin_user, provisioned_tenant
) -> None:
    world = build_world(db_session, project, admin_user.id)
    outsider_project = add_project(db_session, admin_user.id, "Other tenant", provisioned_tenant.id)
    outsider = add_entity(db_session, outsider_project, "Elsewhere", "team")
    # The database refuses a type that names another tenant's project
    # (test_cross_project_declarations_lifecycle), so the endpoint check is what
    # stops a link to another tenant's entity.
    add_type(db_session, project, name="reaches_out", to_type="team")
    db_session.commit()

    with pytest.raises(ProjectionContractError, match="outside this project's tenant"):
        _link(db_session, world, to_id=outsider.id, relationship_type="reaches_out")


def test_an_archived_foreign_entity_cannot_receive_a_new_link(
    db_session: Session, project, admin_user
) -> None:
    from backend.models.base import utcnow

    world = build_world(db_session, project, admin_user.id)
    world.team.archived_at = utcnow()
    db_session.add(world.team)
    db_session.commit()

    with pytest.raises(ProjectionContractError, match="archived"):
        _link(db_session, world)


def test_the_database_stamps_endpoint_projects_whatever_the_writer_sets(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = _link(db_session, world)
    db_session.commit()

    db_session.execute(
        text(
            "UPDATE entity_relationships SET to_entity_project_id = NULL, "
            "from_entity_project_id = :other WHERE id = :id"
        ),
        {"id": edge.id, "other": world.owner.id},
    )
    db_session.expire_all()
    stamped = db_session.get(EntityRelationship, edge.id)
    assert stamped is not None
    assert stamped.to_entity_project_id == world.owner.id
    assert stamped.from_entity_project_id is None

    db_session.execute(
        text(
            "INSERT INTO entity_relationships (id, project_id, tenant_id, from_entity_id, "
            "to_entity_id, relationship_type, properties, created_at, updated_at, "
            "to_entity_project_id) VALUES (gen_random_uuid(), :project, :tenant, :person, "
            ":team, :type, '{}', now(), now(), NULL)"
        ),
        {
            "project": world.home.id,
            "tenant": world.home.tenant_id,
            "person": world.person.id,
            "team": world.team.id,
            "type": "mentors",
        },
    )
    inserted = db_session.execute(
        text(
            "SELECT to_entity_project_id FROM entity_relationships "
            "WHERE relationship_type = 'mentors' AND project_id = :project"
        ),
        {"project": world.home.id},
    ).scalar_one()
    assert inserted == world.owner.id


@pytest.mark.usefixtures("async_redis")
def test_the_linking_project_edits_and_removes_its_link_without_writing_the_other_project(
    admin_client, db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    edge = _link(db_session, world)
    db_session.commit()
    edge_id = edge.id

    dated = admin_client.patch(
        f"/api/ontology/relationships/{edge_id}/valid-interval",
        json={"project_id": str(world.home.id), "valid_from": "2024-01-01", "valid_to": None},
    )
    assert dated.status_code == 200, dated.text

    url = f"/api/ontology/relationships/{edge_id}?project_id={world.home.id}"
    removed = admin_client.delete(url)
    assert removed.status_code == 204, removed.text
    db_session.expire_all()
    assert db_session.get(EntityRelationship, edge_id) is None
    assert admin_client.delete(url).status_code == 404


def _edit_and_remove(client: TestClient, headers: dict[str, str], home: Project, edge_id):
    dated = client.patch(
        f"/api/ontology/relationships/{edge_id}/valid-interval",
        json={"project_id": str(home.id), "valid_from": "2024-01-01", "valid_to": None},
        headers=headers,
    )
    removed = client.delete(
        f"/api/ontology/relationships/{edge_id}?project_id={home.id}", headers=headers
    )
    return dated, removed


def _member_of_both_projects(db_session: Session, world, user: User) -> None:
    """``user`` edits the linking project and only reads the other one."""

    user.tenant_id = world.home.tenant_id
    db_session.add(user)
    for member_project, role in ((world.home, "editor"), (world.owner, "viewer")):
        add_member(
            db_session,
            project_id=member_project.id,
            user_id=user.id,
            role=role,
            added_by=world.home.owner_id,
        )


def _assert_refused_as_missing(client: TestClient, headers: dict[str, str], world, edge_id) -> None:
    missing_dated, missing_removed = _edit_and_remove(client, headers, world.home, uuid.uuid4())
    dated, removed = _edit_and_remove(client, headers, world.home, edge_id)
    assert removed.status_code == 404, removed.text
    assert (dated.status_code, dated.json()) == (missing_dated.status_code, missing_dated.json())
    assert (removed.status_code, removed.json()) == (
        missing_removed.status_code,
        missing_removed.json(),
    )


def _link_kept_unchanged(db_session: Session, edge_id) -> bool:
    db_session.expire_all()
    with owner_role(db_session):
        kept = db_session.get(EntityRelationship, edge_id)
        return kept is not None and kept.valid_from is None


@pytest.mark.usefixtures("async_redis")
def test_a_restricted_record_in_the_other_project_keeps_its_link_from_being_changed(
    client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    """Reading the other project is not enough: the linked record itself must be readable."""

    world = build_world(db_session, project, project.owner_id)
    readable_id = add_entity(db_session, world.owner, "Badgers", "team").id
    team_id = world.team.id
    edge_id = _link(db_session, world).id
    _member_of_both_projects(db_session, world, normal_user)
    sealing = define_dimension(db_session, world.owner, "sealing", ["sealed"])
    restrict_record(db_session, sealing, "entities", team_id, "sealed")
    db_session.commit()
    headers = {"Authorization": f"Bearer {_token_for(normal_user)}"}

    readable = client.get(f"/api/ontology/entities/{readable_id}", headers=headers)
    assert readable.status_code == 200
    # Read with no project named, the record says which project owns it.
    assert readable.json()["project_id"] == str(world.owner.id)
    assert client.get(f"/api/ontology/entities/{team_id}", headers=headers).status_code == 404

    _assert_refused_as_missing(client, headers, world, edge_id)
    assert _link_kept_unchanged(db_session, edge_id)

    # Control: the grant alone lets the same caller edit and remove the link.
    grant_principal(db_session, sealing, AccessPrincipal("user", str(normal_user.id)), "sealed")
    db_session.commit()
    dated, removed = _edit_and_remove(client, headers, world.home, edge_id)
    assert dated.status_code == 200, dated.text
    assert removed.status_code == 204, removed.text


@pytest.mark.usefixtures("async_redis")
def test_a_key_limited_to_the_linking_project_cannot_change_a_link_into_another(
    client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    """The credential's project list applies to the other side, as it does on create."""

    world = build_world(db_session, project, project.owner_id)
    edge_id = _link(db_session, world).id
    _member_of_both_projects(db_session, world, normal_user)
    db_session.commit()
    home_only = issue_key(db_session, normal_user, [world.home.id], ALL_PUBLIC_SCOPES)
    both = issue_key(db_session, normal_user, [world.home.id, world.owner.id], ALL_PUBLIC_SCOPES)

    _assert_refused_as_missing(client, {"Authorization": f"Bearer {home_only}"}, world, edge_id)
    assert _link_kept_unchanged(db_session, edge_id)

    # Control: a key that also lists the other project edits and removes the link.
    dated, removed = _edit_and_remove(
        client, {"Authorization": f"Bearer {both}"}, world.home, edge_id
    )
    assert dated.status_code == 200, dated.text
    assert removed.status_code == 204, removed.text
