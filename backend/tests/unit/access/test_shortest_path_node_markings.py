"""A path node never prints the name of an entity the caller cannot read.

Path entities are loaded on the caller's governed session, so a restricted
entity is simply not returned to a caller without its key. The payload builder
renders a missing entity in the withheld shape (label "?", no type).
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.api.network.shortest_path import (
    _entities_by_id,
    _shortest_path_node_payload,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def reader(db_session: Session, project: Project, normal_user: User) -> None:
    """An ordinary member who may read the project but holds no key."""
    join_organization(db_session, normal_user, project.tenant_id)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()


def _entity(db_session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name=name,
        entity_type="person",
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity


def test_a_restricted_path_node_is_withheld_until_the_reader_holds_its_key(
    db_session: Session, project: Project, normal_user: User
) -> None:
    protected = _entity(db_session, project, "Confidential Informant")
    ordinary = _entity(db_session, project, "Acme")
    defined = define_dimension(db_session, project, "clearance", ["informants"])
    # The fixture session cannot reload a record it may no longer read.
    db_session.refresh(protected)
    db_session.expunge(protected)
    restrict_entity(db_session, defined, protected.id, "informants")
    reader = AccessPrincipal("user", str(normal_user.id))

    with tenant_scope(project.tenant_id), principal_scope(reader):
        found = _entities_by_id(db_session, {protected.id, ordinary.id})
    assert set(found) == {ordinary.id}
    payload = _shortest_path_node_payload(found.get(protected.id), fallback_id=str(protected.id))
    assert payload == {"id": str(protected.id), "label": "?", "entity_type": None}

    grant_principal(db_session, defined, reader, "informants")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        found = _entities_by_id(db_session, {protected.id, ordinary.id})
    assert set(found) == {protected.id, ordinary.id}
    assert (
        _shortest_path_node_payload(found[protected.id], fallback_id=str(protected.id))["label"]
        == "Confidential Informant"
    )
