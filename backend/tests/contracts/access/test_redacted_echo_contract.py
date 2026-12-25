"""Withheld content stays withheld on every path that serializes or echoes it.

Each disclosure is pinned through HTTP for a browser session and for a
project-scoped API key, because the two principals authenticate through
different code and either can be the one that leaks. Access is canonical: row
level security withholds a restricted record, and a protected property's value
lives in the policed protected-value store.

* A relationship the caller may not read is absent from every surface that
  serializes edges, and its valid-time interval never appears: the interval says
  when a withheld fact held, which is part of the fact.
* ``PATCH /relationships/{id}/valid-interval`` writes an edge, so it refuses one
  the caller cannot read, one whose endpoint the caller cannot read, and one the
  caller may read but not write, with the same 404 a missing edge gets, leaving
  the row untouched.
* ``PATCH /entities/{id}/profile`` rewrites the profile, which mirrors every
  value. A caller who may not read one of the record's values is refused before
  anything is written; a cleared caller's echo carries the value.
* ``POST /entities`` echoes its entity, created or matched by identifiers,
  exactly as ``GET /entities/{id}`` renders it: a protected value is absent.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.conftest import _token_for
from backend.tests.contracts.access.project_key_helpers import ALL_PUBLIC_SCOPES, issue_key
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_operation,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

# Distinctive enough that finding them anywhere in a response body is a leak.
_VALID_FROM = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
_VALID_TO = datetime(2022, 8, 9, 10, 11, 12, tzinfo=timezone.utc)
_SECRET_SALARY = "187654"


def _interval_leaked(text: str) -> bool:
    return any(stamp in text for stamp in ("2021-03-04", "2022-08-09"))


@pytest.fixture(params=["session", "project_key"])
def caller_headers(
    request: pytest.FixtureRequest, db_session: Session, project: Project, normal_user: User
) -> dict[str, str]:
    """An editor on ``project`` who holds no admin capability and no access grant."""

    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.flush()
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    db_session.commit()
    if request.param == "session":
        token = _token_for(normal_user)
    else:
        token = issue_key(db_session, normal_user, [project.id], ALL_PUBLIC_SCOPES)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sealing(db_session: Session, project: Project) -> AthleteKeys:
    """A scope dimension whose ``sealed`` key nobody holds until a test grants it."""
    defined = define_dimension(db_session, project, "sealing", ["sealed", "steward"])
    db_session.commit()
    return defined


def grant(db_session: Session, sealing: AthleteKeys, user: User, *values: str) -> None:
    grant_principal(db_session, sealing, AccessPrincipal("user", str(user.id)), *values)
    db_session.commit()


def protect_property(
    db_session: Session, sealing: AthleteKeys, entity_id: uuid.UUID, project: Project, name: str
) -> None:
    """A read requirement on one property: its value leaves the record row."""
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(sealing.dimension, frozenset({sealing.keys["sealed"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session, project.id, AssetKind.ENTITY, entity_id, uuid.uuid4(), {name: requirement}
        )
    db_session.commit()


def _entity(session: Session, project: Project, name: str, **properties: Any) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name=name,
        properties=properties,
        mention_count=1,
    )
    session.add(entity)
    session.flush()
    return entity


def _edge(db_session: Session, project: Project, source: str, target: str) -> EntityRelationship:
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=_entity(db_session, project, source, region="South").id,
        to_entity_id=_entity(db_session, project, target, region="North").id,
        relationship_type="banks_with",
        properties={"since": 2020},
        valid_from=_VALID_FROM,
        valid_to=_VALID_TO,
    )
    db_session.add(edge)
    db_session.commit()
    db_session.refresh(edge)
    db_session.expunge(edge)
    return edge


@pytest.fixture
def restricted_edge(
    db_session: Session, project: Project, sealing: AthleteKeys
) -> EntityRelationship:
    """An edge whose own record requirement the caller does not hold."""
    edge = _edge(db_session, project, "Open Bank", "Partner Bank")
    restrict_record(db_session, sealing, "entity_relationships", edge.id, "sealed")
    db_session.commit()
    return edge


@pytest.fixture
def plain_edge(db_session: Session, project: Project) -> EntityRelationship:
    """An unrestricted edge, so only the gate under test can refuse it."""
    return _edge(db_session, project, "Lake Bank", "River Bank")


def _assert_withheld(edge: EntityRelationship, rows: list[dict[str, Any]], text: str) -> None:
    assert all(row.get("id") != str(edge.id) for row in rows), rows
    assert not _interval_leaked(text), text


def test_relationship_detail_withholds_a_restricted_edge(
    client: TestClient, caller_headers: dict[str, str], restricted_edge: EntityRelationship
) -> None:
    missing = client.get(f"/api/ontology/relationships/{uuid.uuid4()}", headers=caller_headers)
    response = client.get(
        f"/api/ontology/relationships/{restricted_edge.id}", headers=caller_headers
    )
    assert response.status_code == missing.status_code == 404, response.text
    assert response.json() == missing.json()
    assert not _interval_leaked(response.text)


def test_entity_relationship_window_withholds_a_restricted_edge(
    client: TestClient, caller_headers: dict[str, str], restricted_edge: EntityRelationship
) -> None:
    response = client.get(
        f"/api/ontology/entities/{restricted_edge.from_entity_id}/relationships",
        headers=caller_headers,
    )
    assert response.status_code == 200, response.text
    _assert_withheld(restricted_edge, response.json()["relationships"], response.text)


@pytest.mark.parametrize("view", ["full", "summary"])
def test_relationship_batch_withholds_a_restricted_edge(
    client: TestClient,
    caller_headers: dict[str, str],
    restricted_edge: EntityRelationship,
    project: Project,
    view: str,
) -> None:
    response = client.post(
        f"/api/ontology/entities/relationships/batch?project_id={project.id}",
        json={"entity_ids": [str(restricted_edge.from_entity_id)], "view": view},
        headers=caller_headers,
    )
    assert response.status_code == 200, response.text
    rows = [row for item in response.json()["items"] for row in item["relationships"]]
    _assert_withheld(restricted_edge, rows, response.text)


def _patch_interval(
    client: TestClient, headers: dict[str, str], project: Project, relationship_id: uuid.UUID
) -> Any:
    return client.patch(
        f"/api/ontology/relationships/{relationship_id}/valid-interval",
        json={"project_id": str(project.id), "valid_from": "2031-01-01", "valid_to": None},
        headers=headers,
    )


def _assert_refused_as_missing(
    client: TestClient,
    headers: dict[str, str],
    project: Project,
    edge: EntityRelationship,
    db_session: Session,
) -> None:
    """Refused with the exact response a nonexistent edge gets, and not written."""
    missing = _patch_interval(client, headers, project, uuid.uuid4())
    assert missing.status_code == 404, missing.text
    response = _patch_interval(client, headers, project, edge.id)
    assert response.status_code == 404, response.text
    assert response.json() == missing.json(), "the refusal must not reveal why"
    db_session.expire_all()
    with owner_role(db_session):
        row = db_session.get(EntityRelationship, edge.id)
        assert row is not None
        assert (row.valid_from, row.valid_to) == (_VALID_FROM, _VALID_TO)


def test_valid_interval_patch_refuses_a_restricted_edge_until_granted(
    client: TestClient,
    caller_headers: dict[str, str],
    restricted_edge: EntityRelationship,
    project: Project,
    db_session: Session,
    normal_user: User,
    sealing: AthleteKeys,
) -> None:
    _assert_refused_as_missing(client, caller_headers, project, restricted_edge, db_session)

    grant(db_session, sealing, normal_user, "sealed")
    response = _patch_interval(client, caller_headers, project, restricted_edge.id)
    assert response.status_code == 200, response.text
    assert response.json()["valid_from"].startswith("2031-01-01"), response.json()


def test_valid_interval_patch_refuses_an_edge_whose_endpoint_is_withheld(
    client: TestClient,
    caller_headers: dict[str, str],
    plain_edge: EntityRelationship,
    project: Project,
    db_session: Session,
    sealing: AthleteKeys,
) -> None:
    """An edge changes what the graph says about both endpoints."""
    restrict_record(db_session, sealing, "entities", plain_edge.from_entity_id, "sealed")
    db_session.commit()
    _assert_refused_as_missing(client, caller_headers, project, plain_edge, db_session)


def test_valid_interval_patch_refuses_a_write_restricted_edge_it_can_read(
    client: TestClient,
    caller_headers: dict[str, str],
    plain_edge: EntityRelationship,
    project: Project,
    db_session: Session,
    sealing: AthleteKeys,
) -> None:
    """A write-only requirement refuses the write while ordinary reads still work."""
    restrict_operation(db_session, sealing, "relationship", plain_edge.id, "write", "steward")
    db_session.commit()
    read = client.get(f"/api/ontology/relationships/{plain_edge.id}", headers=caller_headers)
    assert read.status_code == 200, read.text
    _assert_refused_as_missing(client, caller_headers, project, plain_edge, db_session)


def test_entity_timeline_does_not_place_a_restricted_edge(
    request: pytest.FixtureRequest,
    client: TestClient,
    caller_headers: dict[str, str],
    restricted_edge: EntityRelationship,
) -> None:
    response = client.get(
        f"/api/ontology/entities/{restricted_edge.from_entity_id}/timeline",
        headers=caller_headers,
    )
    if request.node.callspec.params["caller_headers"] == "project_key":
        # Not on the published key surface, so a key cannot reach it at all.
        assert response.status_code == 403, response.text
        return
    assert response.status_code == 200, response.text
    body = response.json()
    annotations = [a for lane in body["lanes"] for a in lane["annotations"]]
    assert all(a["id"] != str(restricted_edge.id) for a in annotations), body
    assert not _interval_leaked(response.text), response.text


@pytest.fixture
def protected_entity(db_session: Session, project: Project, sealing: AthleteKeys) -> Entity:
    """An entity whose salary carries a requirement nobody holds yet."""
    entity = _entity(db_session, project, "Ada Lovelace", salary=_SECRET_SALARY, city="Madison")
    db_session.commit()
    protect_property(db_session, sealing, entity.id, project, "salary")
    db_session.refresh(entity)
    return entity


@pytest.mark.parametrize(
    "edit",
    [
        {"properties": {"salary": 1}},
        {"properties": {"salary": 1, "city": "Milwaukee"}},
    ],
)
def test_profile_patch_refuses_an_edit_of_a_value_the_caller_cannot_read(
    client: TestClient,
    caller_headers: dict[str, str],
    protected_entity: Entity,
    db_session: Session,
    edit: dict[str, Any],
) -> None:
    read = client.get(f"/api/ontology/entities/{protected_entity.id}", headers=caller_headers)
    assert read.status_code == 200, read.text
    assert _SECRET_SALARY not in read.text, "the GET path is the baseline and must withhold"
    assert "salary" not in read.json()["properties"]

    response = client.patch(
        f"/api/ontology/entities/{protected_entity.id}/profile", json=edit, headers=caller_headers
    )

    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "field_not_editable"
    assert detail["properties"] == ["salary"]
    assert _SECRET_SALARY not in response.text, response.text
    db_session.expire_all()
    with owner_role(db_session):
        row = db_session.get(Entity, protected_entity.id)
        assert row is not None
        assert row.canonical_name == "Ada Lovelace"
        assert (row.properties or {}).get("city") == "Madison"


def test_profile_patch_echo_carries_the_value_for_a_cleared_caller(
    client: TestClient,
    caller_headers: dict[str, str],
    protected_entity: Entity,
    db_session: Session,
    normal_user: User,
    sealing: AthleteKeys,
) -> None:
    """Control: the gate follows the grant, so a cleared caller edits and sees the value."""
    grant(db_session, sealing, normal_user, "sealed")

    response = client.patch(
        f"/api/ontology/entities/{protected_entity.id}/profile",
        json={"display_name": "Countess Lovelace"},
        headers=caller_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["properties"]["salary"] == _SECRET_SALARY


def test_create_entity_echo_withholds_a_protected_property_on_the_matched_path(
    client: TestClient,
    caller_headers: dict[str, str],
    db_session: Session,
    project: Project,
    sealing: AthleteKeys,
) -> None:
    """Create-or-get: the second POST returns the existing entity as GET renders it."""
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="account",
            display_name="A",
            properties=[
                {"name": "salary", "type": "string", "temporal": False},
                {"name": "city", "type": "string", "temporal": False},
            ],
        )
    )
    db_session.commit()
    body = {
        "project_id": str(project.id),
        "entity_type": "account",
        "canonical_name": "Grace Hopper",
        "properties": {"salary": _SECRET_SALARY, "city": "Arlington"},
        "identifiers": [{"namespace": "payroll_id", "value": "GH-1"}],
    }
    created = client.post("/api/ontology/entities", json=body, headers=caller_headers)
    assert created.status_code == 201, created.text
    protect_property(db_session, sealing, uuid.UUID(created.json()["id"]), project, "salary")

    matched = client.post("/api/ontology/entities", json=body, headers=caller_headers)

    assert matched.status_code == 200, matched.text
    assert matched.json()["created"] is False
    assert matched.json()["properties"]["city"] == "Arlington"
    assert "salary" not in matched.json()["properties"]
    assert _SECRET_SALARY not in matched.text, matched.text

    restrict_record(db_session, sealing, "entities", uuid.UUID(created.json()["id"]), "sealed")
    db_session.commit()
    hidden_match = client.post("/api/ontology/entities", json=body, headers=caller_headers)
    assert hidden_match.status_code == 409, hidden_match.text
    assert _SECRET_SALARY not in hidden_match.text
