"""Realtime accounting trusts the service, not a client-reported quantity."""

import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import select

from backend.api.realtime import internal, resources
from backend.config import settings
from backend.core.auth.tokens import create_token
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.project_branches.service import create_project_branch

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("branched", [False, True])
def test_realtime_service_gates_messages_and_settles_only_its_tenant(
    db_session, project, monkeypatch, branched
):
    tenant = Tenant(
        name="Collaboration",
        slug="collaboration",
        settings_json={
            "resources": {
                "allowances": [{"metric": "realtime_messages", "limit": 1}],
                "max_concurrent_connections": 1,
            }
        },
    )
    db_session.add(tenant)
    db_session.flush()
    project = Project(name="Collaboration project", owner_id=project.owner_id, tenant_id=tenant.id)
    db_session.add(project)
    db_session.flush()
    branch_id = None
    if branched:
        branch_id = create_project_branch(
            db_session, project=project, name="Collaboration branch", actor_id=project.owner_id
        ).id
    with selected_branch_scope(branch_id):
        workspace = DocumentWorkspace(
            name="Collaboration document", project_id=project.id, tenant_id=tenant.id
        )
        db_session.add(workspace)
        db_session.flush()
    document = CollabDocument(
        project_id=project.id,
        project_branch_id=branch_id,
        tenant_id=tenant.id,
        asset_kind="document_workspace",
        asset_id=workspace.id,
        hocuspocus_name="test-collaboration",
    )
    with selected_branch_scope(branch_id):
        db_session.add(document)
        db_session.flush()
    claims = {
        "project_branch_id": str(branch_id) if branch_id else None,
        "typ": "realtime_collab",
        "scope": "hocuspocus",
        "collab_document_id": str(document.id),
        "sub": str(project.owner_id),
        "mode": "write",
        "project_id": str(project.id),
        "asset_kind": document.asset_kind,
        "asset_id": str(document.asset_id),
        "doc_key": "test",
        "hocuspocus_name": document.hocuspocus_name,
    }
    db_session.expunge(document)
    token = create_token(claims, timedelta(minutes=5))
    monkeypatch.setattr(settings, "realtime_service_token", "service-test-secret")
    # Also create a deployment connection row: a wrong-tenant disconnect must
    # not settle that shared-scope row as a way around tenant isolation.
    monkeypatch.setattr(settings, "deployment_resource_limits", {})

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(resources, "get_session", session_scope)
    app = FastAPI()
    app.include_router(resources.router)
    app.include_router(internal.router)
    connection = str(uuid.uuid4())
    body = {
        "action": "connect",
        "connection_id": connection,
        "tenant_id": str(tenant.id),
        "token": token,
    }
    headers = {"X-Lodge-Realtime-Token": "service-test-secret"}
    with TestClient(app) as client:
        assert client.post("/resources", json=body).status_code == 403
        wrong_branch_token = create_token(
            {**claims, "project_branch_id": str(uuid.uuid4())}, timedelta(minutes=5)
        )
        assert (
            client.post("/authenticate", json={"token": token}, headers=headers).status_code == 200
        )
        assert (
            client.post(
                "/authenticate", json={"token": wrong_branch_token}, headers=headers
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/resources", json={**body, "token": wrong_branch_token}, headers=headers
            ).status_code
            == 403
        )
        assert client.post("/resources", json=body, headers=headers).status_code == 200
        assert (
            client.post(
                "/resources", json={**body, "connection_id": str(uuid.uuid4())}, headers=headers
            ).status_code
            == 429
        )
        assert (
            client.post(
                "/resources", json={**body, "action": "message", "token": None}, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/resources", json={**body, "action": "message"}, headers=headers
            ).status_code
            == 429
        )
        assert (
            client.post(
                "/resources",
                json={**body, "action": "disconnect", "tenant_id": str(uuid.uuid4())},
                headers=headers,
            ).status_code
            == 200
        )
        rows = db_session.exec(
            select(UsageAdmission).where(UsageAdmission.metric == "realtime_connection_ms")
        ).all()
        assert len(rows) == 2 and all(row.actual is None for row in rows)
        assert (
            client.post(
                "/resources", json={**body, "action": "disconnect", "token": None}, headers=headers
            ).status_code
            == 200
        )
        assert all(row.actual is not None for row in rows)
        assert (
            client.post(
                "/resources", json={**body, "connection_id": str(uuid.uuid4())}, headers=headers
            ).status_code
            == 200
        )


def test_unconfigured_service_is_refused_as_unavailable_not_forbidden(
    db_session, project, monkeypatch
):
    """Collaboration limits without the service token fail as a deployment fault.

    The realtime server reports a 503 to the editor as "service-unavailable"
    rather than Hocuspocus's generic "permission-denied", which read as if the
    viewer had lost access.
    """
    tenant = Tenant(
        name="Unconfigured collaboration",
        slug=f"unconfigured-{uuid.uuid4().hex[:8]}",
        settings_json={"resources": {"max_concurrent_connections": 1}},
    )
    db_session.add(tenant)
    db_session.flush()
    project = Project(name="Unconfigured project", owner_id=project.owner_id, tenant_id=tenant.id)
    db_session.add(project)
    db_session.flush()
    workspace = DocumentWorkspace(
        name="Unconfigured document", project_id=project.id, tenant_id=tenant.id
    )
    db_session.add(workspace)
    db_session.flush()
    document = CollabDocument(
        project_id=project.id,
        tenant_id=tenant.id,
        asset_kind="document_workspace",
        asset_id=workspace.id,
        hocuspocus_name="unconfigured-collaboration",
    )
    db_session.add(document)
    db_session.flush()
    token = create_token(
        {
            "project_branch_id": None,
            "typ": "realtime_collab",
            "scope": "hocuspocus",
            "collab_document_id": str(document.id),
            "sub": str(project.owner_id),
            "mode": "write",
            "project_id": str(project.id),
            "asset_kind": document.asset_kind,
            "asset_id": str(document.asset_id),
            "doc_key": "test",
            "hocuspocus_name": document.hocuspocus_name,
        },
        timedelta(minutes=5),
    )
    db_session.expunge(document)
    monkeypatch.setattr(settings, "realtime_service_token", "")
    monkeypatch.setattr(settings, "deployment_resource_limits", {})

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(resources, "get_session", session_scope)
    app = FastAPI()
    app.include_router(internal.router)
    with TestClient(app) as client:
        response = client.post("/authenticate", json={"token": token})

    assert response.status_code == 503, response.text
    assert "LODGE_REALTIME_SERVICE_TOKEN" in response.json()["detail"]
