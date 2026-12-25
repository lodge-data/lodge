"""API coverage for ontology property-level provenance."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.ontology.provenance.properties import (
    record_entity_property_provenance,
    record_relationship_property_provenance,
)
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import ProjectionEnvelope, start_projection_run
from backend.modules.permissions import add_member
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

pytestmark = pytest.mark.api


def _entity(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Acme",
        aliases=["Acme"],
        properties={"risk_score": 83},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


def _projection_envelope(session: Session, project: Project) -> ProjectionEnvelope:
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_projector",
        write_scope=f"test:{project.id}",
    )
    return envelope


def _restricted_entity(db_session: Session, project: Project) -> tuple[Entity, AthleteKeys]:
    """An entity whose ``risk_score`` requires the ``staff`` key; ``public_label`` is open."""

    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Acme Restricted",
        aliases=["Acme Restricted"],
        properties={"risk_score": 83, "public_label": "visible"},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    keys = define_dimension(db_session, project, "team", ["staff"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {"risk_score": requirement},
        )
    return entity, keys


def _viewer(db_session: Session, project: Project) -> User:
    user = User(
        tenant_id=project.tenant_id,
        email=f"viewer-{uuid.uuid4().hex}@example.test",
        display_name="Viewer",
    )
    db_session.add(user)
    db_session.flush()
    add_member(db_session, project_id=project.id, user_id=user.id, role="viewer")
    return user


def _as(client: TestClient, user: User, project: Project) -> TestClient:
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(user)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    return client


def test_entity_detail_includes_property_provenance_summary(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    table_id = uuid.uuid4()
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="risk_score",
        value=83,
        source_kind=AssetKind.DATATABLE,
        source_id=table_id,
        source_locator={
            "row_key": "row-1",
            "identity": {"account_id": "A1"},
            "cell": {"row_key": "row-1", "column": "risk_score"},
        },
        source_columns=["risk_score"],
        identity_values={"account_id": "A1"},
        tenant_id=project.tenant_id,
        emitter={"kind": "system", "tool_name": "test"},
        projection_envelope=_projection_envelope(db_session, project),
    )
    db_session.commit()

    res = admin_client.get(f"/api/ontology/entities/{entity.id}")

    assert res.status_code == 200
    body = res.json()
    summary = body["property_provenance"]["risk_score"]
    assert summary["evidence_count"] == 1
    assert summary["source_kinds"] == ["datatable"]
    assert summary["has_conflict"] is False


def test_property_provenance_endpoint_returns_bounded_evidence(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    table_id = uuid.uuid4()
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="risk_score",
        value=83,
        source_kind=AssetKind.DATATABLE,
        source_id=table_id,
        source_locator={
            "row_key": "row-1",
            "identity": {"account_id": "A1"},
            "cell": {"row_key": "row-1", "column": "risk_score"},
        },
        source_columns=["risk_score"],
        identity_values={"account_id": "A1"},
        tenant_id=project.tenant_id,
        emitter={"kind": "system", "tool_name": "test"},
        projection_envelope=_projection_envelope(db_session, project),
    )
    db_session.commit()

    res = admin_client.get(f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance")

    assert res.status_code == 200
    body = res.json()
    assert body["property_name"] == "risk_score"
    assert body["pagination"]["summary_status"] == "unavailable_profile_refresh"
    assert body["records"][0]["source"]["id"] == str(table_id)
    assert body["records"][0]["source"]["breadcrumb"] == "Table > row row-1 > risk_score"
    assert body["records"][0]["source_columns"] == ["risk_score"]
    assert body["records"][0]["identity_values"] == {"account_id": "A1"}


def test_property_provenance_endpoint_requires_entity_project_access(
    db_session: Session,
    user_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    db_session.commit()

    res = user_client.get(f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance")

    assert res.status_code == 404


def test_property_provenance_endpoint_enforces_export_controls(
    db_session: Session,
    user_client: TestClient,
    normal_user: User,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    project.export_controls = {"classification": "ITAR"}
    db_session.add(project)
    db_session.commit()

    response = user_client.get(
        f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance"
    )

    assert response.status_code == 403


def test_entity_detail_withholds_a_protected_property_until_granted(
    db_session: Session, client: TestClient, project: Project
) -> None:
    entity, keys = _restricted_entity(db_session, project)
    viewer = _viewer(db_session, project)
    db_session.commit()
    reader = _as(client, viewer, project)

    body = reader.get(f"/api/ontology/entities/{entity.id}").json()
    assert body["properties"]["public_label"] == "visible"
    assert "risk_score" not in body["properties"]
    assert "83" not in str(body["properties"])

    grant_principal(db_session, keys, AccessPrincipal("user", str(viewer.id)), "staff")
    db_session.commit()
    granted = reader.get(f"/api/ontology/entities/{entity.id}").json()
    assert granted["properties"]["risk_score"] == 83


def test_property_provenance_withholds_evidence_for_a_protected_property(
    db_session: Session, client: TestClient, project: Project
) -> None:
    entity, keys = _restricted_entity(db_session, project)
    viewer = _viewer(db_session, project)
    table_id = uuid.uuid4()
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name="risk_score",
        value=83,
        source_kind=AssetKind.DATATABLE,
        source_id=table_id,
        source_locator={
            "row_key": "row-1",
            "identity": {"account_id": "A1"},
            "cell": {"row_key": "row-1", "column": "risk_score"},
        },
        source_columns=["risk_score"],
        identity_values={"account_id": "A1"},
        tenant_id=project.tenant_id,
        emitter={"kind": "system", "tool_name": "test"},
        projection_envelope=_projection_envelope(db_session, project),
    )
    db_session.commit()
    reader = _as(client, viewer, project)
    url = f"/api/ontology/entities/{entity.id}/properties/risk_score/provenance"

    res = reader.get(url)
    assert res.status_code == 200, res.text
    assert res.json()["records"] == []
    assert str(table_id) not in res.text

    grant_principal(db_session, keys, AccessPrincipal("user", str(viewer.id)), "staff")
    db_session.commit()
    granted = reader.get(url)
    assert granted.status_code == 200 and str(table_id) in granted.text


def test_a_restricted_relationship_is_absent_from_every_reader(
    db_session: Session, client: TestClient, project: Project
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Acme",
        aliases=["Acme"],
        properties={"risk_score": 83},
        mention_count=1,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Visible Target",
        aliases=["Visible Target"],
        properties={},
        mention_count=1,
    )
    db_session.add_all([source, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="secret_control",
        properties={},
    )
    db_session.add(relationship)
    db_session.flush()
    keys = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", relationship.id, "staff")
    viewer = _viewer(db_session, project)
    source_id, relationship_id = source.id, relationship.id
    project_id, tenant_id = project.id, project.tenant_id
    db_session.commit()
    with owner_role(db_session), tenant_scope(tenant_id):
        materialize_network_graph_projection(db_session, project_id=project_id, tenant_id=tenant_id)
    db_session.commit()
    reader = _as(client, viewer, project)

    res = reader.get(f"/api/ontology/entities/{source_id}")
    assert res.status_code == 200
    assert res.json()["relationships"] == []
    assert "secret_control" not in res.text
    detail = reader.get(f"/api/ontology/relationships/{relationship_id}")
    assert detail.status_code == 404

    for url, params in (
        ("/api/network/graph", {"project_id": str(project_id), "min_mention_count": 1}),
        ("/api/network/stats", {"project_id": str(project_id)}),
        (f"/api/network/neighbors/{source_id}", {"project_id": str(project_id)}),
    ):
        response = reader.get(url, params=params)
        assert response.status_code == 200, (url, response.text)
        assert "secret_control" not in response.text


def test_relationship_property_provenance_endpoint_returns_evidence(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    source = _entity(db_session, project)
    target = _entity(db_session, project)
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="owns",
    )
    db_session.add(relationship)
    db_session.flush()
    table_id = uuid.uuid4()
    record_relationship_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=source.id,
        relationship_id=relationship.id,
        property_name="relationship_type",
        value="owns",
        source_kind=AssetKind.DATATABLE,
        source_id=table_id,
        source_locator={
            "row_key": "row-1",
            "identity": {"account_id": "A1"},
            "cell": {"row_key": "row-1", "column": "owner_id"},
        },
        source_columns=["owner_id"],
        identity_values={"account_id": "A1"},
        tenant_id=project.tenant_id,
        emitter={"kind": "system", "tool_name": "test"},
        projection_envelope=_projection_envelope(db_session, project),
    )
    db_session.commit()

    res = admin_client.get(
        f"/api/ontology/relationships/{relationship.id}/properties/relationship_type/provenance"
    )

    assert res.status_code == 200
    body = res.json()
    assert body["property_name"] == "relationship_type"
    assert body["summary"]["evidence_count"] == 1
    assert body["records"][0]["output"]["relationship_id"] == str(relationship.id)


@pytest.mark.parametrize("suffix", ["", "/properties/relationship_type/provenance"])
def test_relationship_property_provenance_endpoint_enforces_export_controls(
    db_session: Session,
    user_client: TestClient,
    normal_user: User,
    project: Project,
    suffix: str,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    source = _entity(db_session, project)
    target = _entity(db_session, project)
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="owns",
    )
    db_session.add(relationship)
    project.export_controls = {"classification": "ITAR"}
    db_session.add(project)
    db_session.commit()

    response = user_client.get(f"/api/ontology/relationships/{relationship.id}{suffix}")

    assert response.status_code == 403
