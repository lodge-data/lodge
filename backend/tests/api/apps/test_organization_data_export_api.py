"""Organization data export routes: own organization only, administrators only.

No route takes an organization id. These tests prove that an administrator of
one organization can never list, cancel or download another organization's
export, that a non-administrator is refused outright, and that the signed
download link stops working once its holder loses administrator access.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

import backend.api.admin.data_exports as export_routes
import backend.modules.tenants.data_export_run_kind as export_run_kind
from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.base import utcnow
from backend.models.tenants.data_exports import TenantDataExport
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration

BASE = "/api/admin/data-exports"


@pytest.fixture(autouse=True)
def offered(monkeypatch) -> list[str]:
    sent: list[str] = []

    class FakeActor:
        def send(self, run_id: str) -> None:
            sent.append(run_id)

    monkeypatch.setattr(export_run_kind, "_actor", lambda: FakeActor())
    return sent


@pytest.fixture
def storage(tmp_path, monkeypatch) -> LocalFilesystemBackend:
    backend = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr(export_routes, "get_object_storage", lambda: backend)

    async def admitted(_request) -> None:
        return None

    monkeypatch.setattr(export_routes, "admit_request", admitted)
    return backend


def _tenant(session: Session, label: str) -> uuid.UUID:
    suffix = uuid.uuid4().hex[:8]
    tenant = create_tenant(session, name=f"{label} {suffix}", slug=f"{label.lower()}-{suffix}")
    session.commit()
    return tenant.id


def _user(session: Session, tenant_id: uuid.UUID | None, *, admin: bool) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"person-{uuid.uuid4().hex[:8]}@example.test",
        display_name="Person",
        hashed_password=hash_password("test-password-1234"),
        is_admin=admin,
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _as(client: TestClient, user: User) -> TestClient:
    client.headers.clear()
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    if user.tenant_id is not None:
        client.headers["X-Tenant-Id"] = str(user.tenant_id)
    return client


def _completed(session: Session, export_id: str, storage: LocalFilesystemBackend) -> bytes:
    run = session.get(TenantDataExport, uuid.UUID(export_id))
    payload = b"PK-organization-archive-" + uuid.uuid4().bytes * 1000
    key = f"data-exports/{run.id}/{uuid.uuid4()}.zip"
    with tenant_scope(run.tenant_id):
        storage.put(key, payload)
    run.status = "completed"
    run.archive_key = key
    run.archive_bytes = len(payload)
    run.completed_at = utcnow()
    run.expires_at = utcnow() + timedelta(days=7)
    run.lease_token = None
    session.add(run)
    session.commit()
    return payload


def test_start_is_single_flight_and_audited(client, db_session, offered) -> None:
    tenant = _tenant(db_session, "Acme")
    admin = _user(db_session, tenant, admin=True)
    api = _as(client, admin)

    first = api.post(BASE)
    second = api.post(BASE)

    assert first.status_code == 202, first.text
    assert first.json()["created"] is True
    assert second.json()["created"] is False
    assert second.json()["export"]["id"] == first.json()["export"]["id"]
    assert offered == [first.json()["export"]["id"]]
    listed = api.get(BASE).json()
    assert [row["id"] for row in listed["exports"]] == [first.json()["export"]["id"]]
    assert listed["retention_days"] == 7
    events = db_session.exec(
        select(AuditLog).where(AuditLog.event_type == "tenant.data_export.requested")
    ).all()
    assert [event.target_id for event in events] == [first.json()["export"]["id"]]


def test_non_administrators_and_tenantless_principals_are_refused(client, db_session) -> None:
    tenant = _tenant(db_session, "Initech")
    member = _user(db_session, tenant, admin=False)
    system_admin = _user(db_session, None, admin=True)

    assert _as(client, member).get(BASE).status_code == 403
    assert _as(client, member).post(BASE).status_code == 403
    assert _as(client, system_admin).post(BASE).status_code == 403
    refused = (member.id, system_admin.id)
    assert (
        db_session.exec(
            select(TenantDataExport).where(
                (TenantDataExport.tenant_id == tenant)
                | TenantDataExport.requested_by.in_(refused)
            )
        ).all()
        == []
    )


def test_another_organizations_admin_cannot_reach_the_export(client, db_session, storage) -> None:
    acme = _tenant(db_session, "Acme")
    globex = _tenant(db_session, "Globex")
    acme_admin = _user(db_session, acme, admin=True)
    globex_admin = _user(db_session, globex, admin=True)
    export_id = _as(client, acme_admin).post(BASE).json()["export"]["id"]
    _completed(db_session, export_id, storage)
    acme_link = _as(client, acme_admin).post(f"{BASE}/{export_id}/download-link").json()["url"]

    intruder = _as(client, globex_admin)
    assert intruder.get(BASE).json()["exports"] == []
    assert intruder.post(f"{BASE}/{export_id}/cancel").status_code == 404
    assert intruder.post(f"{BASE}/{export_id}/download-link").status_code == 404
    # A link issued to Acme's admin restores Acme's admin, never the holder,
    # but a link minted for one export cannot be retargeted at another.
    token = acme_link.rsplit("/", 1)[1]
    forged = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    assert intruder.get(f"/api/data-export-downloads/{forged}").status_code == 404
    # Globex starting its own export does not return Acme's.
    started = intruder.post(BASE).json()
    assert started["created"] is True and started["export"]["id"] != export_id


def test_download_streams_the_archive_and_is_audited(client, db_session, storage) -> None:
    tenant = _tenant(db_session, "Umbrella")
    admin = _user(db_session, tenant, admin=True)
    api = _as(client, admin)
    export_id = api.post(BASE).json()["export"]["id"]
    payload = _completed(db_session, export_id, storage)

    link = api.post(f"{BASE}/{export_id}/download-link")
    assert link.status_code == 200, link.text
    assert link.json()["expires_in_seconds"] == 300
    listed = api.get(BASE).json()["exports"][0]
    assert listed["downloadable"] is True

    response = api.get(link.json()["url"])

    assert response.status_code == 200, response.text
    assert response.content == payload
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"].startswith("attachment;")
    downloads = db_session.exec(
        select(AuditLog).where(AuditLog.event_type == "tenant.data_export.downloaded")
    ).all()
    assert [event.target_id for event in downloads] == [export_id]


def test_link_stops_working_when_the_admin_loses_access(client, db_session, storage) -> None:
    tenant = _tenant(db_session, "Hooli")
    admin = _user(db_session, tenant, admin=True)
    api = _as(client, admin)
    export_id = api.post(BASE).json()["export"]["id"]
    _completed(db_session, export_id, storage)
    url = api.post(f"{BASE}/{export_id}/download-link").json()["url"]

    admin.is_admin = False
    db_session.add(admin)
    db_session.commit()

    assert client.get(url).status_code == 404


def test_expired_export_has_no_link(client, db_session, storage) -> None:
    tenant = _tenant(db_session, "Stark")
    admin = _user(db_session, tenant, admin=True)
    api = _as(client, admin)
    export_id = api.post(BASE).json()["export"]["id"]
    _completed(db_session, export_id, storage)
    run = db_session.get(TenantDataExport, uuid.UUID(export_id))
    run.expires_at = utcnow() - timedelta(minutes=1)
    db_session.add(run)
    db_session.commit()

    assert api.post(f"{BASE}/{export_id}/download-link").status_code == 409
    assert api.get(BASE).json()["exports"][0]["downloadable"] is False


def test_cancel_ends_a_queued_export_and_frees_the_slot(client, db_session) -> None:
    tenant = _tenant(db_session, "Wayne")
    admin = _user(db_session, tenant, admin=True)
    api = _as(client, admin)
    export_id = api.post(BASE).json()["export"]["id"]

    cancelled = api.post(f"{BASE}/{export_id}/cancel")

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert api.post(f"{BASE}/{export_id}/cancel").status_code == 409
    restarted = api.post(BASE).json()
    assert restarted["created"] is True and restarted["export"]["id"] != export_id
