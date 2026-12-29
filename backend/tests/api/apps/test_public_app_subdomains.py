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


def test_initial_publish_exposes_subdomain_base_and_claims_slug_atomically(
    monkeypatch: pytest.MonkeyPatch,
    publisher: TestClient,
    project: Project,
) -> None:
    _enable_subdomains(monkeypatch)
    ws_a = _app_workspace(publisher, project)
    ws_b = _app_workspace(publisher, project)

    # Before first publish, GET /publication exposes subdomain_base for managers.
    before = publisher.get(f"/api/app-workspaces/{ws_a['id']}/publication")
    assert before.status_code == 200, before.text
    before_body = before.json()
    assert before_body["publication"] is None
    assert before_body["subdomain_base"] == "lodge.ac"

    # Initial POST /publication claims the subdomain atomically.
    pub_a = publisher.post(
        f"/api/app-workspaces/{ws_a['id']}/publication",
        json={
            "revision": ws_a["revision"],
            "javascript": "export default function App(){return null}",
            "css": "",
            "theme": {"mode": "system", "tone": "neutral", "tokens": {}},
            "subdomain_slug": "Hoops-Analytics",
        },
    )
    assert pub_a.status_code == 200, pub_a.text
    assert pub_a.json()["publication"]["subdomain_slug"] == "hoops-analytics"
    assert pub_a.json()["publication"]["subdomain_url"] == "https://hoops-analytics.lodge.ac"

    # Colliding subdomain on initial publish fails with 409 and leaves ws_b unpublished.
    pub_b = publisher.post(
        f"/api/app-workspaces/{ws_b['id']}/publication",
        json={
            "revision": ws_b["revision"],
            "javascript": "export default function App(){return null}",
            "css": "",
            "theme": {"mode": "system", "tone": "neutral", "tokens": {}},
            "subdomain_slug": "hoops-analytics",
        },
    )
    assert pub_b.status_code == 409, pub_b.text
    still_unpublished = publisher.get(f"/api/app-workspaces/{ws_b['id']}/publication")
    assert still_unpublished.status_code == 200
    assert still_unpublished.json()["publication"] is None


def test_custom_favicon_roundtrips_through_publication_manifest_and_signin_page(
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
) -> None:
    workspace = _app_workspace(publisher, project)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
        '<circle cx="8" cy="8" r="6"/></svg>'
    )

    # External favicon URLs are refused with 422.
    bad = publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={
            "revision": workspace["revision"],
            "javascript": "export default function App(){return null}",
            "css": "",
            "theme": {
                "mode": "system",
                "tone": "neutral",
                "tokens": {},
                "favicon": "https://evil.example/icon.png",
            },
        },
    )
    assert bad.status_code == 422, bad.text

    # Inline SVG favicon is sanitized, stored on publication, and returned in manifest.
    pub = publisher.post(
        f"/api/app-workspaces/{workspace['id']}/publication",
        json={
            "revision": workspace["revision"],
            "javascript": "export default function App(){return null}",
            "css": "",
            "theme": {"mode": "system", "tone": "neutral", "tokens": {}, "favicon": svg},
        },
    )
    assert pub.status_code == 200, pub.text
    pub_body = pub.json()["publication"]
    favicon_data_url = pub_body["favicon"]
    assert isinstance(favicon_data_url, str)
    assert favicon_data_url.startswith("data:image/svg+xml;base64,")

    # Default organization mode: 401 sign-in page carries theme.favicon.
    sign_in = visitor.get(f"/api/public-apps/{pub_body['token']}")
    assert sign_in.status_code == 401, sign_in.text
    assert sign_in.json()["detail"]["theme"]["favicon"] == favicon_data_url

    # Link mode: 200 manifest also carries theme.favicon.
    access = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/access",
        json={"mode": "link"},
    )
    assert access.status_code == 200, access.text
    reloaded = publisher.get(f"/api/app-workspaces/{workspace['id']}/publication")
    assert reloaded.status_code == 200
    link_token = reloaded.json()["publication"]["token"]
    manifest = visitor.get(f"/api/public-apps/{link_token}")
    assert manifest.status_code == 200, manifest.text
    assert manifest.json()["theme"]["favicon"] == favicon_data_url
