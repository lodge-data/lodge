"""API coverage for the per-property source names read."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import ProjectionEnvelope, start_projection_run
from backend.modules.permissions import add_member
from backend.tests.conftest import _token_for
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
)
from backend.tests.support.protected_values import protect_property

pytestmark = pytest.mark.api


def _entity(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Acme",
        aliases=["Acme"],
        properties={"risk_score": 83, "region": "NA"},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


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


def _table(db_session: Session, project: Project, name: str) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "value", "type": "TEXT"}],
        row_count=1,
        source_filename=f"{name}.csv",
    )
    db_session.add(table)
    db_session.flush()
    return table


def _envelope(session: Session, project: Project) -> ProjectionEnvelope:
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


def _record(
    db_session: Session,
    project: Project,
    entity: Entity,
    *,
    property_name: str,
    value: object,
    table: DataTable,
) -> None:
    record_entity_property_provenance(
        db_session,
        project_id=project.id,
        entity_id=entity.id,
        property_name=property_name,
        value=value,
        source_kind=AssetKind.DATATABLE,
        source_id=table.id,
        source_locator={
            "row_key": "row-1",
            "identity": {"account_id": "A1"},
            "cell": {"row_key": "row-1", "column": property_name},
        },
        source_columns=[property_name],
        identity_values={"account_id": "A1"},
        tenant_id=project.tenant_id,
        emitter={"kind": "system", "tool_name": "test"},
        projection_envelope=_envelope(db_session, project),
    )


def test_property_sources_name_each_source_table(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    roster = _table(db_session, project, "Roster 2025")
    scouting = _table(db_session, project, "Scouting tab")
    _record(db_session, project, entity, property_name="risk_score", value=83, table=roster)
    _record(db_session, project, entity, property_name="risk_score", value=80, table=scouting)
    _record(db_session, project, entity, property_name="region", value="NA", table=roster)
    db_session.commit()

    res = admin_client.get(f"/api/ontology/entities/{entity.id}/property-sources")

    assert res.status_code == 200
    body = res.json()
    assert body["complete"] is True
    assert body["properties"]["risk_score"] == [
        {"kind": "datatable", "id": str(roster.id), "name": "Roster 2025"},
        {"kind": "datatable", "id": str(scouting.id), "name": "Scouting tab"},
    ]
    assert body["properties"]["region"] == [
        {"kind": "datatable", "id": str(roster.id), "name": "Roster 2025"},
    ]


def test_property_sources_keep_unnamed_sources(
    db_session: Session,
    admin_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    missing = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="gone",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[],
    )
    _record(db_session, project, entity, property_name="region", value="NA", table=missing)
    db_session.commit()

    res = admin_client.get(f"/api/ontology/entities/{entity.id}/property-sources")

    assert res.status_code == 200
    assert res.json()["properties"]["region"] == [
        {"kind": "datatable", "id": str(missing.id), "name": None},
    ]


def test_property_sources_name_nothing_of_an_unreadable_protected_value(
    db_session: Session, client: TestClient, project: Project
) -> None:
    entity = _entity(db_session, project)
    secret = _table(db_session, project, "Secret risk model")
    roster = _table(db_session, project, "Roster 2025")
    _record(db_session, project, entity, property_name="risk_score", value=83, table=secret)
    _record(db_session, project, entity, property_name="region", value="NA", table=roster)
    keys = define_dimension(db_session, project, "team", ["staff"])
    protect_property(db_session, keys, entity.id, "risk_score", "staff")
    viewer = _viewer(db_session, project)
    db_session.commit()
    reader = _as(client, viewer, project)
    url = f"/api/ontology/entities/{entity.id}/property-sources"

    # Each source row carries one property's value, so an uncleared reader loses
    # the protected property's sources and keeps the others.
    res = reader.get(url)
    assert res.status_code == 200, res.text
    assert res.json()["properties"] == {
        "region": [{"kind": "datatable", "id": str(roster.id), "name": "Roster 2025"}]
    }
    assert "risk_score" not in res.text
    assert "Secret risk model" not in res.text and str(secret.id) not in res.text

    grant_principal(db_session, keys, AccessPrincipal("user", str(viewer.id)), "staff")
    db_session.commit()
    granted = reader.get(url).json()
    assert granted["properties"]["risk_score"][0]["name"] == "Secret risk model"
    assert granted["properties"]["region"][0]["name"] == "Roster 2025"


def test_property_sources_of_a_restricted_record_are_not_found(
    db_session: Session, client: TestClient, project: Project
) -> None:
    entity = _entity(db_session, project)
    entity_id = entity.id
    roster = _table(db_session, project, "Roster 2025")
    _record(db_session, project, entity, property_name="region", value="NA", table=roster)
    keys = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, keys, entity_id, "staff")
    viewer = _viewer(db_session, project)
    db_session.commit()

    res = _as(client, viewer, project).get(f"/api/ontology/entities/{entity_id}/property-sources")

    assert res.status_code == 404
    assert "Roster 2025" not in res.text


def test_property_sources_require_entity_project_access(
    db_session: Session,
    user_client: TestClient,
    project: Project,
) -> None:
    entity = _entity(db_session, project)
    db_session.commit()

    res = user_client.get(f"/api/ontology/entities/{entity.id}/property-sources")

    assert res.status_code == 404


def test_property_sources_enforce_export_controls(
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

    res = user_client.get(f"/api/ontology/entities/{entity.id}/property-sources")

    assert res.status_code == 403
