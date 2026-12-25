from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.operations.project_artifact_recoveries import (
    STATUS_CANCELLED,
    ProjectArtifactRecovery,
)
from backend.modules.tenants.service import create_tenant


def _manifest(project_id: uuid.UUID) -> dict:
    return {
        "version": 1,
        "project": {"id": str(project_id), "name": "Recovered project"},
        "connectors": [],
        "files": [],
        "tables": [],
    }


def test_admin_can_enqueue_and_cancel_recovery(
    admin_client: TestClient,
    db_session: Session,
    monkeypatch,
) -> None:
    sent: list[str] = []
    monkeypatch.setattr(
        "backend.workers.operations.project_artifact_recoveries.run_project_artifact_recovery.send",
        lambda job_id: sent.append(job_id),
    )
    project_id = uuid.uuid4()
    response = admin_client.post(
        "/api/admin/dr/project-artifact-recoveries",
        json=_manifest(project_id),
    )
    assert response.status_code == 202, response.text
    recovery_id = response.json()["id"]
    assert sent == [recovery_id]

    cancelled = admin_client.post(f"/api/admin/dr/project-artifact-recoveries/{recovery_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == STATUS_CANCELLED
    row = db_session.exec(select(ProjectArtifactRecovery)).one()
    assert row.cancel_requested is True


def test_non_admin_cannot_enqueue_recovery(user_client: TestClient) -> None:
    response = user_client.post(
        "/api/admin/dr/project-artifact-recoveries",
        json=_manifest(uuid.uuid4()),
    )
    assert response.status_code == 403


def test_admin_can_recover_project_for_original_tenant_owner(
    admin_client: TestClient,
    db_session: Session,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "backend.workers.operations.project_artifact_recoveries.run_project_artifact_recovery.send",
        lambda _job_id: None,
    )
    tenant_id = create_tenant(db_session, name="Recovered", slug=f"recovered-{uuid.uuid4().hex}").id
    owner = User(
        email=f"recovered-owner-{tenant_id}@test.local",
        display_name="Recovered owner",
        is_active=True,
        tenant_id=tenant_id,
    )
    db_session.add(owner)
    db_session.commit()
    db_session.refresh(owner)
    project_id = uuid.uuid4()
    body = _manifest(project_id)
    body["project"]["tenant_id"] = str(tenant_id)
    body["project"]["owner_id"] = str(owner.id)

    response = admin_client.post(
        "/api/admin/dr/project-artifact-recoveries",
        json=body,
    )

    assert response.status_code == 202, response.text
    recovery = db_session.get(ProjectArtifactRecovery, uuid.UUID(response.json()["id"]))
    assert recovery is not None
    assert recovery.tenant_id == tenant_id
    assert recovery.manifest["project"]["owner_id"] == str(owner.id)
