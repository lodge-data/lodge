from __future__ import annotations

import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.platform import branding as branding_api
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.branding import BrandingSettings, set_branding


def _client(session_factory, monkeypatch) -> TestClient:
    app = FastAPI()
    app.include_router(branding_api.router, prefix="/api")
    monkeypatch.setattr(branding_api, "get_session", session_factory)
    return TestClient(app)


def test_public_branding_returns_null_without_unambiguous_tenant(
    db_session: Session,
    session_factory,
    monkeypatch,
    without_default_test_tenant,
) -> None:
    client = _client(session_factory, monkeypatch)

    response = client.get("/api/branding")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == branding_api.PUBLIC_BRANDING_CACHE_CONTROL
    assert response.json() is None


def test_public_branding_returns_single_active_tenant_branding(
    db_session: Session,
    session_factory,
    monkeypatch,
    without_default_test_tenant,
) -> None:
    client = _client(session_factory, monkeypatch)

    tenant = Tenant(
        id=uuid.uuid4(),
        name="Acme Research",
        slug="acme",
        display_name="Acme Research Group",
    )
    db_session.add(tenant)
    db_session.flush()
    set_branding(
        db_session,
        tenant_id=tenant.id,
        branding=BrandingSettings(
            display_name="Acme Research Group",
            logo_url="https://cdn.example/acme.svg",
            primary_color="#0f172a",
            accent_color="#0ea5e9",
            support_email="ops@acme.example",
            default_locale="fr",
            default_theme="dark",
        ),
    )
    db_session.commit()

    response = client.get("/api/branding")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == branding_api.PUBLIC_BRANDING_CACHE_CONTROL
    assert response.json() == {
        "display_name": "Acme Research Group",
        "logo_url": "https://cdn.example/acme.svg",
        "primary_color": "#0f172a",
        "accent_color": "#0ea5e9",
        "background_color": None,
        "foreground_color": None,
        "card_color": None,
        "muted_color": None,
        "border_color": None,
        "destructive_color": None,
        "support_email": "ops@acme.example",
        "default_locale": "fr",
        "default_theme": "dark",
        # Set only when a verified custom domain names the tenant.
        "custom_domain": None,
        "organization_slug": None,
        "landings": [],
    }


def test_public_branding_returns_null_for_multiple_active_tenants(
    db_session: Session,
    session_factory,
    monkeypatch,
    without_default_test_tenant,
) -> None:
    client = _client(session_factory, monkeypatch)

    db_session.add(
        Tenant(
            id=uuid.uuid4(),
            name="Acme Research",
            slug="acme",
            display_name="Acme Research Group",
        )
    )
    db_session.add(
        Tenant(
            id=uuid.uuid4(),
            name="Beta Research",
            slug="beta",
            display_name="Beta Research Group",
        )
    )
    db_session.commit()

    response = client.get("/api/branding")

    assert response.status_code == 200
    assert response.json() is None


def test_public_logo_reads_the_logo_tenants_storage_scope(
    db_session: Session,
    session_factory,
    monkeypatch,
    tmp_path,
) -> None:
    """An anonymous logo request carries no ambient tenant.

    The upload stores the logo under the uploader's tenant scope, so the
    public read has to enter that tenant's scope; tenant-scoped storage
    refuses an unscoped read with ``UnscopedAccessError`` (a 500).
    """
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.enterprise.api import admin_branding
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

    storage = TenantScopedBackend(
        LocalFilesystemBackend(tmp_path / "objects", signing_secret="logo-scope-test")
    )
    monkeypatch.setattr(admin_branding, "get_object_storage", lambda: storage)
    monkeypatch.setattr(admin_branding, "get_session", session_factory)

    tenant = Tenant(id=uuid.uuid4(), name="Logo Tenant", slug=f"logo-{uuid.uuid4().hex[:8]}")
    db_session.add(tenant)
    db_session.flush()
    set_branding(
        db_session,
        tenant_id=tenant.id,
        branding=BrandingSettings(logo_content_type="image/png"),
    )
    db_session.commit()
    with tenant_scope(tenant.id):
        storage.put(f"tenant-logos/{tenant.id}", b"\x89PNG-logo", content_type="image/png")

    app = FastAPI()
    app.include_router(admin_branding.public_router, prefix="/api")
    with tenant_scope(None):
        response = TestClient(app).get(f"/api/branding/logo/{tenant.id}")

    assert response.status_code == 200, response.text
    assert response.content == b"\x89PNG-logo"
    assert response.headers["content-type"] == "image/png"
