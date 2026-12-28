"""Self-serve hosted app subdomains (<slug>.<base>) and clean host resolution."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.enterprise.tenants.domains import verified_hostnames
from backend.enterprise.tenants.request_host import forget_cached_hosts
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish

pytestmark = pytest.mark.integration


def _enable_subdomains(monkeypatch: pytest.MonkeyPatch, base: str = "lodge.ac") -> None:
    monkeypatch.setattr(settings, "public_app_subdomain_base", base)
    forget_cached_hosts()


def test_claim_resolve_and_clear_app_subdomain(
    monkeypatch: pytest.MonkeyPatch,
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
    db_session: Session,
) -> None:
    _enable_subdomains(monkeypatch)
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]
    url = f"/api/app-workspaces/{workspace['id']}/publication/subdomain"

    claimed = publisher.put(url, json={"slug": "Basketball-Study"})
    assert claimed.status_code == 200, claimed.text
    pub = claimed.json()["publication"]
    assert pub["subdomain_slug"] == "basketball-study"
    assert pub["subdomain_url"] == "https://basketball-study.lodge.ac"
    assert pub["subdomain_base"] == "lodge.ac"

    # Branding resolves the subdomain host directly to a `/` app landing.
    branding = visitor.get("/api/branding", headers={"host": "basketball-study.lodge.ac"})
    assert branding.status_code == 200, branding.text
    body = branding.json()
    assert body["custom_domain"] == "basketball-study.lodge.ac"
    assert body["landings"] == [{"path": "/", "opens": "app", "link": token}]

    # TLS reconciler picks up the live subdomain automatically.
    with tenant_scope(None):
        hosts = verified_hostnames(db_session)
    assert "basketball-study.lodge.ac" in hosts

    # Audit log records the change.
    with tenant_scope(project.tenant_id):
        audits = db_session.exec(
            select(AuditLog).where(AuditLog.event_type == "public_app.subdomain.update")
        ).all()
    assert [a.details["subdomain_slug"] for a in audits] == ["basketball-study"]

    # Clearing releases the slug from both branding and TLS hosts.
    cleared = publisher.put(url, json={"slug": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["publication"]["subdomain_slug"] is None
    assert cleared.json()["publication"]["subdomain_url"] is None
    with tenant_scope(None):
        assert "basketball-study.lodge.ac" not in verified_hostnames(db_session)
    gone = visitor.get("/api/branding", headers={"host": "basketball-study.lodge.ac"})
    assert gone.status_code == 404


def test_subdomain_validation_collisions_and_revoke_release(
    monkeypatch: pytest.MonkeyPatch,
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
    db_session: Session,
) -> None:
    _enable_subdomains(monkeypatch)
    ws_a = _app_workspace(publisher, project)
    ws_b = _app_workspace(publisher, project)
    _publish(publisher, ws_a)
    _publish(publisher, ws_b)

    url_a = f"/api/app-workspaces/{ws_a['id']}/publication/subdomain"
    url_b = f"/api/app-workspaces/{ws_b['id']}/publication/subdomain"

    # Reserved and malformed slugs are refused with 422.
    assert publisher.put(url_a, json={"slug": "www"}).status_code == 422
    assert publisher.put(url_a, json={"slug": "api"}).status_code == 422
    assert publisher.put(url_a, json={"slug": "-bad"}).status_code == 422
    assert publisher.put(url_a, json={"slug": "a"}).status_code == 422

    # Claiming on A blocks B with 409.
    assert publisher.put(url_a, json={"slug": "hoops"}).status_code == 200
    collision = publisher.put(url_b, json={"slug": "hoops"})
    assert collision.status_code == 409

    # Revoking A frees the slug immediately for B and stops serving A.
    revoked = publisher.delete(f"/api/app-workspaces/{ws_a['id']}/publication")
    assert revoked.status_code in (200, 204)
    assert visitor.get("/api/branding", headers={"host": "hoops.lodge.ac"}).status_code == 404
    with tenant_scope(None):
        assert "hoops.lodge.ac" not in verified_hostnames(db_session)

    claimed_b = publisher.put(url_b, json={"slug": "hoops"})
    assert claimed_b.status_code == 200, claimed_b.text
    assert claimed_b.json()["publication"]["subdomain_slug"] == "hoops"


def test_subdomain_requires_manage_authority_and_renaming_syncs_display_name(
    monkeypatch: pytest.MonkeyPatch,
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
) -> None:
    _enable_subdomains(monkeypatch)
    workspace = _app_workspace(publisher, project)
    token = _publish(publisher, workspace)["token"]

    unauth = visitor.put(
        f"/api/app-workspaces/{workspace['id']}/publication/subdomain",
        json={"slug": "hijack"},
    )
    assert unauth.status_code == 401

    renamed = publisher.patch(
        f"/api/assets/app_workspace/{workspace['id']}/name",
        json={"name": "Fresh Basketball App"},
    )
    assert renamed.status_code == 200, renamed.text
    manifest = visitor.get(f"/api/public-apps/{token}")
    assert manifest.status_code == 200
    assert manifest.json()["name"] == "Fresh Basketball App"
