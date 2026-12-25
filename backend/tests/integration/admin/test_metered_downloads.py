"""Signed capabilities use the same complete-response quota as authenticated APIs."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.tenants import Tenant
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend


def test_signed_download_is_complete_then_next_request_is_refused(
    db_session, tmp_path, monkeypatch
):
    from backend.api import objects
    from backend.core.middleware import resource_metering
    from backend.modules.metering import operation, request_lease

    tenant = Tenant(
        name="Downloads",
        slug="metered-downloads",
        settings_json={"resources": {"allowances": [{"metric": "egress_bytes", "limit": 8}]}},
    )
    db_session.add(tenant)
    db_session.commit()
    engine = db_session.get_bind()
    monkeypatch.setattr(resource_metering, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(operation, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(request_lease, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(objects.settings, "object_storage_signing_key", "test-download-secret")
    monkeypatch.setattr(objects.settings, "object_storage_tenant_scoped", True)
    raw = LocalFilesystemBackend(tmp_path)
    backend = TenantScopedBackend(
        MeteredStorageBackend(raw, signing_secret="test-download-secret", tenant_scoped=True)
    )
    monkeypatch.setattr(objects, "get_object_storage", lambda: backend)
    payload = b"complete downloadable object " * 10000
    raw.put(f"tenants/{tenant.id}/full.bin", payload)
    with tenant_scope(tenant.id):
        url = backend.generate_download_url("full.bin")
    app = FastAPI()
    app.include_router(objects.router, prefix="/api")
    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    with TestClient(app) as client:
        first = client.get(url)
        assert first.status_code == 200
        assert first.content == payload
        assert client.get(url).status_code == 429
        # A v2 capability cannot be stripped into a legacy local capability.
        assert client.get(url.replace("/v2.", "/", 1)).status_code == 403
