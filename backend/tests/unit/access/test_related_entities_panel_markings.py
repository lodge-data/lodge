"""The operations related-entities panel obeys canonical record access.

The panel prints a neighbour's identity (name, type, avatar) and the edge's own
properties. A read requirement on a neighbour withholds it; a protected edge
property is absent unless the reader is cleared for it. Both are decided by
row-level security on the reader's governed session.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.runtime_related_entities import related_entities
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)

pytestmark = pytest.mark.unit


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


@contextmanager
def _as(project: Project, user: User) -> Iterator[AccessPrincipal]:
    principal = AccessPrincipal("user", str(user.id))
    with tenant_scope(project.tenant_id), principal_scope(principal):
        yield principal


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


def _edge(
    db_session: Session,
    project: Project,
    source: Entity,
    target: Entity,
    properties: dict,
) -> EntityRelationship:
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="knows",
        properties=properties,
    )
    db_session.add(edge)
    db_session.commit()
    db_session.refresh(edge)
    return edge


def _panel(db_session: Session, project: Project, subject: Entity, reader: User):
    with _as(project, reader):
        related, counts = related_entities(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            source_entity_ids=[subject.id],
            type_by_name={},
        )
    return related.get(subject.id, []), counts


def test_a_restricted_neighbour_is_listed_only_for_an_entitled_reader(
    db_session: Session, project: Project, normal_user: User
) -> None:
    subject = _entity(db_session, project, "Jane Roe")
    protected = _entity(db_session, project, "Confidential Informant")
    ordinary = _entity(db_session, project, "Acme")
    _edge(db_session, project, subject, protected, {})
    _edge(db_session, project, subject, ordinary, {})
    defined = define_dimension(db_session, project, "cases", ["witness"])
    # The fixture session cannot reload a record it may no longer read.
    db_session.refresh(protected)
    db_session.expunge(protected)
    restrict_entity(db_session, defined, protected.id, "witness")

    rows, counts = _panel(db_session, project, subject, normal_user)
    names = {row.canonical_name for row in rows}
    assert "Confidential Informant" not in names
    assert "Acme" in names
    assert protected.id not in {row.entity_id for row in rows}
    # A count that included withheld neighbours would be an existence oracle.
    assert counts[subject.id] == len(rows) == 1

    with _as(project, normal_user) as principal:
        grant_principal(db_session, defined, principal, "witness")
    rows, counts = _panel(db_session, project, subject, normal_user)
    assert {row.canonical_name for row in rows} == {"Confidential Informant", "Acme"}
    assert counts[subject.id] == 2


def test_a_protected_edge_property_is_absent_unless_cleared(
    db_session: Session, project: Project, normal_user: User
) -> None:
    subject = _entity(db_session, project, "Jane Roe")
    other = _entity(db_session, project, "Acme")
    edge = _edge(
        db_session,
        project,
        subject,
        other,
        {"handler_codename": "BLUEBIRD", "since": "2024"},
    )
    defined = define_dimension(db_session, project, "handlers", ["handler"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["handler"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.RELATIONSHIP,
            edge.id,
            uuid.uuid4(),
            {"handler_codename": requirement},
        )
    # The projection moved the value out of the stored row; drop stale instances.
    db_session.expire_all()

    rows, _ = _panel(db_session, project, subject, normal_user)
    assert len(rows) == 1
    props = rows[0].relationship_properties
    assert props.get("since") == "2024"
    assert "handler_codename" not in props
    assert "BLUEBIRD" not in str(rows[0].model_dump())

    with _as(project, normal_user) as principal:
        grant_principal(db_session, defined, principal, "handler")
    rows, _ = _panel(db_session, project, subject, normal_user)
    assert rows[0].relationship_properties["handler_codename"] == "BLUEBIRD"
