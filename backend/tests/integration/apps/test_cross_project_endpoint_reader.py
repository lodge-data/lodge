"""Linking to another project's record needs that project's ontology data read.

Seeing a project is not enough: the writer must hold ``ontology.data.read`` on
the project that owns the endpoint. A principal that is not a person is refused,
and a system worker with no principal runs a saved mapping whose author was
checked when it was saved. Every refusal reads like a missing entity.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.cross_project import require_endpoint_reader
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.tests.support.cross_project_world import build_world
from backend.tests.support.project_read_world import add_member, add_role, add_user

pytestmark = pytest.mark.integration


def _member(session: Session, project, capabilities: list[str]) -> AccessPrincipal:
    connection = session.connection()
    user, role = uuid.uuid4(), uuid.uuid4()
    add_user(connection, user, project.tenant_id)
    add_role(
        connection, role, project.tenant_id, scope="project", capabilities=capabilities, reads=True
    )
    add_member(connection, project.id, user, role, project.tenant_id)
    session.commit()
    return AccessPrincipal("user", str(user))


def _check(session: Session, project, principal: AccessPrincipal | None) -> None:
    if principal is None:
        require_endpoint_reader(session, project.id, role="target")
        return
    with tenant_scope(project.tenant_id), principal_scope(principal):
        require_endpoint_reader(session, project.id, role="target")


def test_only_a_person_with_ontology_data_read_on_the_owner_may_link(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    owner = world.owner
    # The viewer can open the owner project and read its schema, not its records.
    viewer = _member(db_session, owner, ["project.read", "ontology.schema.read"])
    reader = _member(db_session, owner, ["project.read", "ontology.data.read"])
    stranger = _member(db_session, world.home, ["project.read", "ontology.data.read"])

    _check(db_session, owner, reader)
    _check(db_session, owner, None)
    for refused in (
        viewer,
        stranger,
        AccessPrincipal("user", str(uuid.uuid4())),
        AccessPrincipal("app", str(uuid.uuid4())),
    ):
        with pytest.raises(ProjectionContractError, match="does not belong to ontology write"):
            _check(db_session, owner, refused)


def test_the_credential_a_person_acts_with_keeps_its_project_list(
    db_session: Session, project, admin_user
) -> None:
    from backend.core.auth.acting_credential import acting_credential_scope
    from backend.core.auth.base import AuthUser

    world = build_world(db_session, project, admin_user.id)
    reader = _member(db_session, world.owner, ["project.read", "ontology.data.read"])
    key = AuthUser(
        user_id=reader.principal_id,
        email="key@test.local",
        display_name="Key",
        granted_project_ids=[world.home.id],
    )

    # The person reads the owner project; the key they act with does not reach it.
    with acting_credential_scope(key):
        with pytest.raises(ProjectionContractError, match="does not belong to ontology write"):
            _check(db_session, world.owner, reader)
    with acting_credential_scope(
        key.model_copy(update={"granted_project_ids": [world.home.id, world.owner.id]})
    ):
        _check(db_session, world.owner, reader)
    # A credential of someone else is never borrowed.
    stranger_key = key.model_copy(update={"user_id": str(uuid.uuid4())})
    with acting_credential_scope(stranger_key):
        _check(db_session, world.owner, reader)
