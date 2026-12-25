"""Graph fact proposals must not carry withheld property values to a caller.

A proposal stores the existing edge's raw properties (``current_payload``), the
properties it would write (``proposed_payload``), and for a profile fact the
single property's ``proposed_value`` / ``current_value``. ``GET /fact-proposals``
needs only read access, so every project member could otherwise read a value the
record readers withhold. These tests pin the response, not the storage: the
database keeps the true values so accepting still writes them. Restrictions are
canonical: access tuples and protected-value rules, with grants as clearance.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.conftest import _token_for
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

BASE = "/api/admin/ontology/fact-proposals"


def _envelope(session: Session, project: Project):
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=project.id,
        source_locator={"row_key": "row-1", "identity": {"id": "A1"}},
        trigger_kind="test",
        projector_id="api_test_projector",
        write_scope=f"api_test:{project.id}",
    )
    return envelope


def _entities(session: Session, project: Project) -> tuple[Entity, Entity]:
    envelope = _envelope(session, project)
    source = create_entity(
        session, project.id, "person", "Ada", {"city": "Madison"}, projection_envelope=envelope
    )
    target = create_entity(
        session, project.id, "organization", "Lovelace Lab", projection_envelope=envelope
    )
    session.commit()
    return source, target


def _edge(
    session: Session, project: Project, source: Entity, target: Entity, **props: Any
) -> EntityRelationship:
    edge = create_relationship(
        session,
        project.id,
        source.id,
        target.id,
        "works_at",
        properties=props,
        projection_envelope=_envelope(session, project),
    )
    session.commit()
    return edge


def _protect(
    session: Session, defined: AthleteKeys, kind: AssetKind, target: uuid.UUID, name: str
) -> None:
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["staff"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session, defined.project_id, kind, target, uuid.uuid4(), {name: requirement}
        )

    @contextmanager
    def system_session() -> Iterator[Session]:
        with owner_role(session):
            yield session

    drain(system_session)  # type: ignore[arg-type]


@pytest.fixture
def member(db_session: Session, project: Project) -> User:
    user = User(
        tenant_id=project.tenant_id,
        email=f"member-{uuid.uuid4().hex}@example.test",
        display_name="Member",
    )
    db_session.add(user)
    db_session.flush()
    add_member(
        db_session, project_id=project.id, user_id=user.id, role="viewer", added_by=project.owner_id
    )
    db_session.commit()
    return user


def _as(client: TestClient, user: User, project: Project) -> TestClient:
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(user)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    return client


def _items(client: TestClient, project: Project) -> list[dict[str, Any]]:
    response = client.get(BASE, params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _proposal(
    session: Session,
    project: Project,
    source: Entity,
    target: Entity,
    *,
    current_payload: dict[str, Any],
) -> OntologyGraphFactProposal:
    row = OntologyGraphFactProposal(
        project_id=project.id,
        tenant_id=project.tenant_id,
        proposal_key=f"test:{uuid.uuid4()}",
        fact_kind="relationship",
        title="Ada works at Lovelace Lab",
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="works_at",
        proposed_payload={"properties": {"salary": "250000", "role": "analyst"}},
        current_payload=current_payload,
    )
    session.add(row)
    session.commit()
    return row


def test_member_without_clearance_does_not_receive_a_protected_edge_value(
    client: TestClient, db_session: Session, project: Project, member: User
) -> None:
    source, target = _entities(db_session, project)
    edge = _edge(db_session, project, source, target, salary="180000", role="engineer")
    edge_id = edge.id
    defined = define_dimension(db_session, project, "team", ["staff"])
    _protect(db_session, defined, AssetKind.RELATIONSHIP, edge_id, "salary")
    stored = _proposal(
        db_session,
        project,
        source,
        target,
        current_payload={
            "relationship_id": str(edge_id),
            "properties": {"salary": "180000", "role": "engineer"},
        },
    )

    item = _items(_as(client, member, project), project)[0]
    assert item["current_payload"]["properties"] == {"role": "engineer"}
    assert item["proposed_payload"]["properties"] == {"role": "analyst"}
    assert "180000" not in str(item) and "250000" not in str(item)
    # The row keeps the truth so an accept still writes it.
    db_session.refresh(stored)
    assert stored.current_payload["properties"]["salary"] == "180000"

    grant_principal(db_session, defined, AccessPrincipal("user", str(member.id)), "staff")
    db_session.commit()
    cleared = _items(client, project)[0]
    assert cleared["current_payload"]["properties"] == {"salary": "180000", "role": "engineer"}
    assert cleared["proposed_payload"]["properties"] == {"salary": "250000", "role": "analyst"}


def test_an_unreadable_edge_withholds_every_value_of_its_proposal(
    client: TestClient, db_session: Session, project: Project, member: User
) -> None:
    source, target = _entities(db_session, project)
    edge = _edge(db_session, project, source, target, salary="180000")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "entity_relationships", edge.id, "staff")
    _proposal(
        db_session,
        project,
        source,
        target,
        current_payload={"relationship_id": str(edge.id), "properties": {"salary": "180000"}},
    )
    db_session.commit()

    item = _items(_as(client, member, project), project)[0]
    assert item["current_payload"]["properties"] == {}
    assert item["proposed_payload"]["properties"] == {}


def test_proposal_for_an_edge_that_does_not_exist_yet_keeps_its_own_values(
    client: TestClient, db_session: Session, project: Project, member: User
) -> None:
    source, target = _entities(db_session, project)
    other = create_entity(
        db_session,
        project.id,
        "organization",
        "Other Lab",
        projection_envelope=_envelope(db_session, project),
    )
    db_session.commit()
    # A protected property on an UNRELATED edge (different endpoints) must not
    # leak onto a proposal that addresses no existing row.
    unrelated = _edge(db_session, project, source, other, salary="1")
    defined = define_dimension(db_session, project, "team", ["staff"])
    _protect(db_session, defined, AssetKind.RELATIONSHIP, unrelated.id, "salary")
    _proposal(db_session, project, source, target, current_payload={})

    item = _items(_as(client, member, project), project)[0]
    assert item["proposed_payload"]["properties"] == {"salary": "250000", "role": "analyst"}
    assert item["current_payload"] == {}
