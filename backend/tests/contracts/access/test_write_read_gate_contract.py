"""A write that names an existing record runs the read gates first.

``GET /entities/{id}`` hides an entity whose record requirement the caller does
not hold (row-level security). A caller in that position, or one who may read
the entity but not write it, must not be able to edit the entity, file a fact
against it, append to its history, or link it into the graph, and must not learn
it exists by trying: each refusal is byte-for-byte the response a random id gets,
and nothing is written.

The same writes echo what they wrote, so they also honour the project
content-read controls (export controls) ``GET`` applies: a caller ``GET``
refuses with 403 is refused by the write with the same 403, before it writes.

Every case runs for a browser session and a project-scoped API key, because the
two principals authenticate through different code.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.contracts.access.test_redacted_echo_contract import (  # noqa: F401 -- fixture
    _entity,
    caller_headers,
    grant,
    sealing,
)
from backend.tests.support.guest_access import (
    AthleteKeys,
    owner_role,
    restrict_operation,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_RELATIONSHIP_TYPE = "audits"
_NAME = "Original Name"

Request = tuple[str, str, dict[str, Any]]


@dataclass(frozen=True)
class WriteRoute:
    """A write that names ``target`` by id; ``other`` is a readable counterpart."""

    name: str
    build: Callable[[Project, uuid.UUID, uuid.UUID], Request]
    written: Callable[[Session, uuid.UUID], bool]
    # Not in the public manifest: an API key is refused before the route runs.
    session_only: bool = False


def _count(session: Session, statement: Any) -> int:
    return len(session.exec(statement).all())


_ROUTES = [
    WriteRoute(
        "profile_patch",
        lambda project, target, other: (
            "PATCH",
            f"/api/ontology/entities/{target}/profile",
            {"display_name": "Rewritten"},
        ),
        lambda session, target: session.get(Entity, target).canonical_name != _NAME,
    ),
    WriteRoute(
        "profile_proposal",
        lambda project, target, other: (
            "POST",
            f"/api/ontology/entities/{target}/profile/proposals",
            {"property_name": "city", "proposed_value": "Elsewhere"},
        ),
        lambda session, target: (
            _count(
                session,
                select(OntologyGraphFactProposal).where(
                    col(OntologyGraphFactProposal.target_entity_id) == target
                ),
            )
            > 0
        ),
        session_only=True,
    ),
    WriteRoute(
        "timeseries_observations",
        lambda project, target, other: (
            "POST",
            f"/api/ontology/entities/{target}/timeseries/visits/observations",
            {
                "project_id": str(project.id),
                "observations": [
                    {
                        "observed_at": "2026-08-31T12:00:00Z",
                        "value": 3,
                        "value_type": "number",
                        "evidence": "Gate contract observation.",
                    }
                ],
            },
        ),
        lambda session, target: (
            _count(
                session,
                select(EntityTimeSeriesObservation).where(
                    col(EntityTimeSeriesObservation.entity_id) == target
                ),
            )
            > 0
        ),
    ),
    WriteRoute(
        "relationship_create",
        lambda project, target, other: (
            "POST",
            "/api/ontology/relationships",
            {
                "project_id": str(project.id),
                "from_entity_id": str(other),
                "to_entity_id": str(target),
                "relationship_type": _RELATIONSHIP_TYPE,
            },
        ),
        lambda session, target: (
            _count(
                session,
                select(EntityRelationship).where(col(EntityRelationship.to_entity_id) == target),
            )
            > 0
        ),
    ),
    WriteRoute(
        "relationship_proposal",
        lambda project, target, other: (
            "POST",
            "/api/ontology/relationships/proposals",
            {
                "from_entity_id": str(other),
                "to_entity_id": str(target),
                "relationship_type": _RELATIONSHIP_TYPE,
            },
        ),
        lambda session, target: (
            _count(
                session,
                select(OntologyGraphFactProposal).where(
                    col(OntologyGraphFactProposal.to_entity_id) == target
                ),
            )
            > 0
        ),
        session_only=True,
    ),
]


@pytest.fixture
def graph(db_session: Session, project: Project) -> Callable[..., tuple[Entity, Entity]]:
    """Builds a target and a readable counterpart under a wildcard relationship type."""
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=_RELATIONSHIP_TYPE,
            display_name="Audits",
            from_entity_type="*",
            to_entity_type="*",
            cardinality="many_to_many",
        )
    )
    db_session.commit()

    def build(**target_properties: Any) -> tuple[Entity, Entity]:
        target = _entity(db_session, project, _NAME, city="Madison", **target_properties)
        other = _entity(db_session, project, "Counterpart", city="Verona")
        db_session.commit()
        for entity in (target, other):
            db_session.refresh(entity)
            db_session.expunge(entity)
        return target, other

    return build


def _written(session: Session, route: WriteRoute, target: uuid.UUID) -> bool:
    """Whether the write landed, read as the schema owner (the target may be withheld)."""
    session.expire_all()
    with owner_role(session):
        return route.written(session, target)


def _send(client: TestClient, headers: dict[str, str], request: Request) -> Any:
    method, path, body = request
    return client.request(method, path, json=body, headers=headers)


def _refused_to_keys(
    request: pytest.FixtureRequest,
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    project: Project,
    route: WriteRoute,
    target: Entity,
    other: Entity,
) -> bool:
    """A session-only route refuses every API key outright; nothing else to prove."""
    if not route.session_only or request.node.callspec.params["caller_headers"] != "project_key":
        return False
    response = _send(client, headers, route.build(project, target.id, other.id))
    assert response.status_code == 403, response.text
    db_session.expire_all()
    assert not _written(db_session, route, target.id)
    return True


def _assert_refused_as_missing(
    client: TestClient,
    headers: dict[str, str],
    db_session: Session,
    project: Project,
    route: WriteRoute,
    target: Entity,
    other: Entity,
) -> None:
    missing = _send(client, headers, route.build(project, uuid.uuid4(), other.id))
    assert 400 <= missing.status_code < 500, missing.text
    response = _send(client, headers, route.build(project, target.id, other.id))
    assert response.status_code == missing.status_code, response.text
    assert response.json() == missing.json(), "the refusal must not reveal why"
    db_session.expire_all()
    assert not _written(db_session, route, target.id), f"{route.name} wrote through the refusal"


@pytest.mark.parametrize("route", _ROUTES, ids=lambda route: route.name)
def test_write_refuses_an_entity_the_read_withholds_until_granted(
    client: TestClient,
    caller_headers: dict[str, str],  # noqa: F811
    db_session: Session,
    project: Project,
    normal_user: User,
    graph: Callable[..., tuple[Entity, Entity]],
    route: WriteRoute,
    request: pytest.FixtureRequest,
    sealing: AthleteKeys,  # noqa: F811
) -> None:
    target, other = graph()
    if _refused_to_keys(request, client, caller_headers, db_session, project, route, target, other):
        return
    restrict_record(db_session, sealing, "entities", target.id, "sealed")
    db_session.commit()
    read = client.get(f"/api/ontology/entities/{target.id}", headers=caller_headers)
    assert read.status_code == 404, "the GET path is the baseline and must hide the entity"

    _assert_refused_as_missing(client, caller_headers, db_session, project, route, target, other)

    # Control: the grant alone turns the same request into a write.
    grant(db_session, sealing, normal_user, "sealed")
    allowed = _send(client, caller_headers, route.build(project, target.id, other.id))
    assert allowed.status_code < 300, allowed.text
    db_session.expire_all()
    assert _written(db_session, route, target.id)


@pytest.mark.parametrize("route", _ROUTES, ids=lambda route: route.name)
def test_write_refuses_an_entity_restricted_for_write_only(
    client: TestClient,
    caller_headers: dict[str, str],  # noqa: F811
    db_session: Session,
    project: Project,
    graph: Callable[..., tuple[Entity, Entity]],
    route: WriteRoute,
    request: pytest.FixtureRequest,
    sealing: AthleteKeys,  # noqa: F811
) -> None:
    """A write-only requirement refuses the write while the read still serves it."""
    target, other = graph()
    if _refused_to_keys(request, client, caller_headers, db_session, project, route, target, other):
        return
    restrict_operation(db_session, sealing, "entity", target.id, "write", "steward")
    db_session.commit()
    read = client.get(f"/api/ontology/entities/{target.id}", headers=caller_headers)
    assert read.status_code == 200, "an operation-only requirement leaves the read open"

    _assert_refused_as_missing(client, caller_headers, db_session, project, route, target, other)


# --- project content-read controls on write echoes -------------------------


def _flag_itar(session: Session, project: Project) -> None:
    project.export_controls = {"classification": "ITAR", "justification": "write gate"}
    session.add(project)
    session.commit()


def _interval_edge(session: Session, project: Project, source: Entity, target: Entity) -> Any:
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=_RELATIONSHIP_TYPE,
        properties={},
        valid_from=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    session.add(edge)
    session.commit()
    return edge.id


def _echo_writes(
    session: Session, project: Project, target: Entity, other: Entity
) -> dict[str, tuple[Request, Callable[[], bool]]]:
    """Each write that echoes graph content, and how to tell whether it wrote."""
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id, project_id=project.id, name="account", display_name="A"
        )
    )
    session.commit()
    # Points away from ``target``, so any edge into it was made by the write.
    edge_id = _interval_edge(session, project, target, other)

    return {
        "create_entity": (
            (
                "POST",
                "/api/ontology/entities",
                {
                    "project_id": str(project.id),
                    "entity_type": "account",
                    "canonical_name": "Export Probe",
                },
            ),
            lambda: (
                _count(session, select(Entity).where(col(Entity.canonical_name) == "Export Probe"))
                > 0
            ),
        ),
        "create_relationship": (
            (
                "POST",
                "/api/ontology/relationships",
                {
                    "project_id": str(project.id),
                    "from_entity_id": str(other.id),
                    "to_entity_id": str(target.id),
                    "relationship_type": _RELATIONSHIP_TYPE,
                },
            ),
            lambda: (
                _count(
                    session,
                    select(EntityRelationship).where(
                        col(EntityRelationship.to_entity_id) == target.id
                    ),
                )
                > 0
            ),
        ),
        "profile_patch": (
            (
                "PATCH",
                f"/api/ontology/entities/{target.id}/profile",
                {"display_name": "Rewritten"},
            ),
            lambda: session.get(Entity, target.id).canonical_name != _NAME,
        ),
        "interval_patch": (
            (
                "PATCH",
                f"/api/ontology/relationships/{edge_id}/valid-interval",
                {"project_id": str(project.id), "valid_from": "2031-01-01", "valid_to": None},
            ),
            lambda: session.get(EntityRelationship, edge_id).valid_from.year == 2031,
        ),
    }


@pytest.mark.parametrize(
    "write", ["create_entity", "create_relationship", "profile_patch", "interval_patch"]
)
def test_write_echo_honours_export_controls_as_get_does(
    client: TestClient,
    caller_headers: dict[str, str],  # noqa: F811
    db_session: Session,
    project: Project,
    normal_user: User,
    graph: Callable[..., tuple[Entity, Entity]],
    write: str,
) -> None:
    target, other = graph()
    request, written = _echo_writes(db_session, project, target, other)[write]
    _flag_itar(db_session, project)
    read = client.get(f"/api/ontology/entities/{target.id}", headers=caller_headers)
    assert read.status_code == 403, "the GET path is the baseline and must refuse"

    response = _send(client, caller_headers, request)

    assert response.status_code == 403, response.text
    assert response.json() == read.json(), "the write refuses as the read does"
    db_session.expire_all()
    assert not written(), f"{write} wrote through the refusal"

    # Control: the clearance GET asks for admits the same write.
    normal_user.us_person_certified = True
    db_session.add(normal_user)
    db_session.commit()
    assert client.get(f"/api/ontology/entities/{target.id}", headers=caller_headers).is_success
    allowed = _send(client, caller_headers, request)
    assert allowed.status_code < 300, allowed.text
    db_session.expire_all()
    assert written()
