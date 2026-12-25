"""Managed pipeline admin API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from sqlalchemy import func, select

from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant
from backend.tests.api.pipelines.admin_managed_pipelines_helpers import *  # noqa: F403
from backend.tests.support.tenants import add_tenant

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_cross_project_upstream_materialization_trigger_is_rejected(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    transform = _create_transform(db_session, project, admin_user)
    other_project = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(other_project)
    db_session.flush()
    other_table = _datatable(
        db_session,
        other_project,
        name="Other Contacts",
        columns=_columns("name"),
    )

    response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_transform_only_payload(
            project,
            transform,
            triggers=[
                {
                    "trigger_key": "when_contacts_change",
                    "trigger_type": "upstream_materialization",
                    "display_name": "When contacts change",
                    "config": {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(other_table.id),
                    },
                }
            ],
        ),
    )

    assert response.status_code == 422
    assert "different project" in response.json()["detail"]


def test_patch_writes_new_definition_version(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_definition_payload(project, connector),
    ).json()

    patched = admin_client.patch(
        f"/api/admin/pipelines/definitions/{created['id']}",
        json={"name": "Live market data pipeline v2"},
    )
    assert patched.status_code == 200
    assert patched.json()["active_version"] == 2

    versions = admin_client.get(f"/api/admin/pipelines/definitions/{created['id']}/versions")
    assert versions.status_code == 200
    body = versions.json()
    assert [version["version"] for version in body] == [1, 2]
    assert body[0]["snapshot"]["name"] == "Live market data pipeline"
    assert body[1]["snapshot"]["name"] == "Live market data pipeline v2"

    no_op = admin_client.patch(f"/api/admin/pipelines/definitions/{created['id']}", json={})
    assert no_op.status_code == 200
    assert no_op.json()["active_version"] == 2

    rows = db_session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == uuid.UUID(created["id"]))
        .order_by(ManagedPipelineDefinitionVersion.version)
    ).all()
    assert len(rows) == 2
    assert rows[0].graph_fingerprint != rows[1].graph_fingerprint


def test_pause_and_delete_archive_definition(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_definition_payload(project, connector),
    ).json()

    paused = admin_client.post(f"/api/admin/pipelines/definitions/{created['id']}/pause")
    assert paused.status_code == 200
    assert paused.json()["triggers_enabled"] is False
    assert paused.json()["active_version"] == 1

    deleted = admin_client.delete(f"/api/admin/pipelines/definitions/{created['id']}")
    assert deleted.status_code == 204

    active_list = admin_client.get(
        "/api/admin/pipelines/definitions",
        params={"project_id": str(project.id)},
    )
    assert active_list.status_code == 200
    active_rows = active_list.json()
    assert active_rows == []

    archived_list = admin_client.get(
        "/api/admin/pipelines/definitions",
        params={"project_id": str(project.id), "include_archived": "true"},
    )
    assert archived_list.status_code == 200
    archived_rows = [row for row in archived_list.json() if row["id"] == created["id"]]
    assert len(archived_rows) == 1
    assert archived_rows[0]["archived_at"] is not None
    assert archived_rows[0]["archived_at"] is not None


def test_archived_definition_name_can_be_reused(
    admin_client: TestClient,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    payload = _definition_payload(project, connector)
    created = admin_client.post("/api/admin/pipelines/definitions", json=payload).json()

    deleted = admin_client.delete(f"/api/admin/pipelines/definitions/{created['id']}")
    assert deleted.status_code == 204

    reused = admin_client.post("/api/admin/pipelines/definitions", json=payload)
    assert reused.status_code == 201
    assert reused.json()["id"] != created["id"]


def test_owner_id_must_match_project_tenant(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    other_owner = _create_admin(
        db_session,
        email="other-tenant-owner@test.local",
        tenant_id=add_tenant(db_session),
    )
    payload = _definition_payload(project, connector)
    payload["owner_id"] = str(other_owner.id)

    response = admin_client.post("/api/admin/pipelines/definitions", json=payload)

    assert response.status_code == 422
    assert "owner_id belongs to a different tenant" in response.json()["detail"]


def test_a_tenant_scoped_admin_cannot_own_a_legacy_projects_pipeline(
    client: TestClient,
    db_session: Session,
    provisioned_tenant: Tenant,
) -> None:
    tenant_id = provisioned_tenant.id
    admin = _create_admin(
        db_session,
        email="tenant-admin-legacy-project@test.local",
        tenant_id=tenant_id,
    )
    project = Project(
        id=uuid.uuid4(),
        name="Legacy Project",
        owner_id=admin.id,
    )
    db_session.add(project)
    db_session.flush()
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        project_id=project.id,
        connector_type="google_drive",
        display_name="Legacy Drive",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake-legacy-token"}),
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()

    client.headers.update({"Authorization": f"Bearer {issue_token_pair(admin).access_token}"})
    response = client.post(
        "/api/admin/pipelines/definitions",
        json=_definition_payload(project, connector),
    )

    # The creator owns what they create, and a project outside every organization
    # cannot borrow the authority of a person in one.
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "owner_id belongs to a different tenant"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(ManagedPipelineDefinition)
            .where(ManagedPipelineDefinition.project_id == project.id)
        )
        == 0
    )


def test_create_uses_global_admin_actor_before_a_cross_tenant_default_owner(
    admin_client: TestClient,
    db_session: Session,
    admin_user: User,
) -> None:
    tenant_a = add_tenant(db_session)
    tenant_b = add_tenant(db_session)
    stale_owner = _create_admin(
        db_session,
        email="stale-project-owner@test.local",
        tenant_id=tenant_b,
    )
    project = Project(
        id=uuid.uuid4(),
        name="Tenant Project With Stale Owner",
        owner_id=stale_owner.id,
        tenant_id=tenant_a,
    )
    db_session.add(project)
    db_session.flush()
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=tenant_a,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Tenant A Drive",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake-tenant-token"}),
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()

    response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json=_definition_payload(project, connector),
    )

    assert admin_user.tenant_id is None
    assert response.status_code == 201, response.text
    assert response.json()["owner_id"] == str(admin_user.id)


def test_tenant_isolation_rejects_other_tenant_admin(
    client: TestClient,
    db_session: Session,
    provisioned_tenant: Tenant,
) -> None:
    tenant_a = provisioned_tenant.id
    tenant_b = create_tenant(db_session, name="Pipeline Tenant B", slug="pipeline-tenant-b").id
    admin_a = _create_admin(db_session, email="tenant-a-admin@test.local", tenant_id=tenant_a)
    admin_b = _create_admin(db_session, email="tenant-b-admin@test.local", tenant_id=tenant_b)
    project = Project(
        id=uuid.uuid4(),
        name="Tenant A Project",
        owner_id=admin_a.id,
        tenant_id=tenant_a,
    )
    db_session.add(project)
    db_session.flush()
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=tenant_a,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Tenant A Drive",
        credentials_encrypted=encrypt_credentials({"refresh_token": "fake-tenant-token"}),
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()

    client.headers.update({"Authorization": f"Bearer {issue_token_pair(admin_a).access_token}"})
    created = client.post(
        "/api/admin/pipelines/definitions",
        json=_definition_payload(project, connector),
    )
    assert created.status_code == 201

    client.headers.update({"Authorization": f"Bearer {issue_token_pair(admin_b).access_token}"})
    listing = client.get(
        "/api/admin/pipelines/definitions",
        params={"project_id": str(project.id)},
    )
    assert listing.status_code == 404

    direct = client.get(f"/api/admin/pipelines/definitions/{created.json()['id']}")
    assert direct.status_code == 404
