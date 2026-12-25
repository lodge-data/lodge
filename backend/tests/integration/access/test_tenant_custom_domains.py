"""Integration tests for per-tenant custom domains."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import _current_tenant_id
from backend.enterprise.api.admin_branding import (
    admin_router as admin_branding_router,
)
from backend.enterprise.api.admin_branding import (
    public_router as branding_public_router,
)
from backend.enterprise.api.admin_tenant_domains import admin_router as admin_domains_router
from backend.enterprise.tenants.domains import (
    DomainCollisionError,
    InvalidDomainError,
    add_domain,
    challenge_record_name,
    list_domains,
    remove_domain,
    resolve_domain_by_host,
    validate_domain,
)
from backend.models.access.users import User
from backend.models.tenants.custom_domains import TenantCustomDomain
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.branding import BrandingSettings, set_branding

pytestmark = pytest.mark.integration


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(admin_domains_router, prefix="/api")
    app.include_router(admin_branding_router, prefix="/api")
    app.include_router(branding_public_router, prefix="/api")
    from backend.api.auth import get_current_user, require_admin

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[require_admin] = _stub_admin
    app.dependency_overrides[get_current_user] = _stub_admin
    return app


def _seed_tenant(
    db_session: Session,
    *,
    name: str = "Acme",
    slug: str = "acme",
    display_name: str | None = None,
    deleted: bool = False,
) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=name,
        slug=slug,
        display_name=display_name,
        status="deleted" if deleted else "active",
        settings_json={},
        deleted_at=datetime.now(timezone.utc) if deleted else None,
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant


# ---------------------------------------------------------------------------
# validate_domain — pure function
# ---------------------------------------------------------------------------


class TestValidateDomain:
    def test_lowercases_and_trims(self) -> None:
        assert validate_domain("  ACME.Example.Com  ") == "acme.example.com"

    def test_strips_trailing_dot(self) -> None:
        assert validate_domain("acme.example.com.") == "acme.example.com"

    def test_accepts_subdomains(self) -> None:
        assert validate_domain("a.b.c.example.com") == "a.b.c.example.com"

    def test_rejects_empty(self) -> None:
        with pytest.raises(InvalidDomainError):
            validate_domain("")
        with pytest.raises(InvalidDomainError):
            validate_domain("   ")

    def test_rejects_bare_hostname(self) -> None:
        # No `.` → not a routable FQDN.
        with pytest.raises(InvalidDomainError):
            validate_domain("acme")

    def test_rejects_ipv4_literal(self) -> None:
        with pytest.raises(InvalidDomainError):
            validate_domain("192.168.1.1")

    def test_rejects_ipv6_literal(self) -> None:
        with pytest.raises(InvalidDomainError):
            validate_domain("::1")
        with pytest.raises(InvalidDomainError):
            validate_domain("2001:db8::1")

    def test_rejects_reserved_tlds(self) -> None:
        for bad in (
            "router.local",
            "service.test",
            "host.localhost",
            "x.invalid",
            "y.example",
            "internal.internal",
        ):
            with pytest.raises(InvalidDomainError):
                validate_domain(bad)

    def test_rejects_underscore(self) -> None:
        # RFC-1123 hostname: alphanumeric + hyphen only.
        with pytest.raises(InvalidDomainError):
            validate_domain("acme_lab.example.com")

    def test_rejects_leading_or_trailing_hyphen(self) -> None:
        with pytest.raises(InvalidDomainError):
            validate_domain("-acme.example.com")
        with pytest.raises(InvalidDomainError):
            validate_domain("acme-.example.com")

    def test_rejects_oversize(self) -> None:
        # Single label up to 63 is fine, but > 253 total fails.
        long_label = "a" * 63
        domain = ".".join([long_label] * 5) + ".example.com"  # > 253
        with pytest.raises(InvalidDomainError):
            validate_domain(domain)

    def test_rejects_label_over_63(self) -> None:
        long_label = "a" * 64
        with pytest.raises(InvalidDomainError):
            validate_domain(f"{long_label}.example.com")


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestService:
    def test_add_then_list(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")
        add_domain(db_session, tenant_id=tenant.id, domain="support.acme.example.com")
        db_session.commit()
        rows = list_domains(db_session, tenant_id=tenant.id)
        assert [r.domain for r in rows] == [
            "acme.example.com",
            "support.acme.example.com",
        ]

    def test_add_canonicalizes(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        row = add_domain(db_session, tenant_id=tenant.id, domain="ACME.Example.Com.")
        db_session.commit()
        assert row.domain == "acme.example.com"

    def test_add_idempotent_same_tenant(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        first = add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")
        db_session.commit()
        second = add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")
        # Same row returned, no IntegrityError.
        assert first.id == second.id

    def test_collision_across_tenants_raises(self, db_session: Session) -> None:
        t1 = _seed_tenant(db_session, name="T1", slug="t1")
        t2 = _seed_tenant(db_session, name="T2", slug="t2")
        add_domain(db_session, tenant_id=t1.id, domain="acme.example.com")
        db_session.commit()
        with pytest.raises(DomainCollisionError):
            add_domain(db_session, tenant_id=t2.id, domain="acme.example.com")

    def test_add_unknown_tenant_raises(self, db_session: Session) -> None:
        with pytest.raises(LookupError):
            add_domain(db_session, tenant_id=uuid.uuid4(), domain="acme.example.com")

    def test_add_deleted_tenant_raises(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session, deleted=True)
        with pytest.raises(LookupError):
            add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")

    def test_remove_returns_true_on_owner(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        row = add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")
        db_session.commit()
        assert remove_domain(db_session, tenant_id=tenant.id, domain_id=row.id) is True
        db_session.commit()
        assert list_domains(db_session, tenant_id=tenant.id) == []

    def test_remove_cross_tenant_returns_false(self, db_session: Session) -> None:
        # Cross-tenant id-probe must NOT delete the row + must
        # NOT distinguish from "missing" — same false return so
        # the endpoint maps both to 404.
        t1 = _seed_tenant(db_session, name="T1", slug="t1")
        t2 = _seed_tenant(db_session, name="T2", slug="t2")
        row = add_domain(db_session, tenant_id=t1.id, domain="acme.example.com")
        db_session.commit()
        assert remove_domain(db_session, tenant_id=t2.id, domain_id=row.id) is False
        # Row still exists for t1.
        assert len(list_domains(db_session, tenant_id=t1.id)) == 1

    def test_remove_unknown_returns_false(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        assert remove_domain(db_session, tenant_id=tenant.id, domain_id=uuid.uuid4()) is False


# ---------------------------------------------------------------------------
# resolve_domain_by_host (returns the verified domain row or None)
# ---------------------------------------------------------------------------


class TestResolveByHost:
    def test_resolves_exact_match(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        resolved = resolve_domain_by_host(db_session, host="acme.example.com")
        assert resolved is not None
        assert resolved.tenant_id == tenant.id

    def test_strips_port(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        resolved = resolve_domain_by_host(db_session, host="acme.example.com:443")
        assert resolved is not None
        assert resolved.tenant_id == tenant.id

    def test_lowercases_host(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        resolved = resolve_domain_by_host(db_session, host="ACME.Example.COM")
        assert resolved is not None
        assert resolved.tenant_id == tenant.id

    def test_pending_domain_does_not_resolve(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")
        db_session.commit()
        assert resolve_domain_by_host(db_session, host="acme.example.com") is None

    def test_unknown_returns_none(self, db_session: Session) -> None:
        assert resolve_domain_by_host(db_session, host="ghost.example.com") is None

    def test_empty_returns_none(self, db_session: Session) -> None:
        assert resolve_domain_by_host(db_session, host="") is None
        assert resolve_domain_by_host(db_session, host=None) is None

    def test_ip_literal_returns_none(self, db_session: Session) -> None:
        # IP literals never resolve — even if somehow a row
        # existed in the table (DB constraint should have
        # rejected it at insert time, but defense-in-depth).
        assert resolve_domain_by_host(db_session, host="192.168.1.1") is None
        assert resolve_domain_by_host(db_session, host="[::1]:443") is None

    def test_deleted_tenant_returns_none(self, db_session: Session) -> None:
        # Tenant gets soft-deleted AFTER its domain was bound.
        # Public endpoint must NOT serve a tombstoned tenant's
        # branding via the still-present domain row.
        tenant = _seed_tenant(db_session)
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        tenant.status = "deleted"
        tenant.deleted_at = datetime.now(timezone.utc)
        db_session.add(tenant)
        db_session.commit()
        assert resolve_domain_by_host(db_session, host="acme.example.com") is None

    def test_malformed_host_returns_none(self, db_session: Session) -> None:
        # Bare hostnames + reserved TLDs + underscores all
        # short-circuit before reaching the DB.
        assert resolve_domain_by_host(db_session, host="acme") is None
        assert resolve_domain_by_host(db_session, host="router.local") is None
        assert resolve_domain_by_host(db_session, host="acme_lab.example.com") is None


# ---------------------------------------------------------------------------
# Admin endpoints
# ---------------------------------------------------------------------------


class TestAdminDomainEndpoints:
    def test_list_empty(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/admin/tenant/domains")
            assert res.status_code == 200
            assert res.json() == []
        finally:
            _current_tenant_id.reset(token)

    def test_post_then_list(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/admin/tenant/domains",
                json={"domain": "Acme.Example.com"},
            )
            assert res.status_code == 201
            body = res.json()
            assert body["domain"] == "acme.example.com"  # canonicalized
            assert body["tenant_id"] == str(tenant.id)
            assert body["verification_status"] == "pending"
            assert body["verification_record_name"] == "_lodge-verify.acme.example.com"
            assert body["verification_token"].startswith("lodge-domain-")
            res2 = client.get("/api/admin/tenant/domains")
            assert len(res2.json()) == 1
        finally:
            _current_tenant_id.reset(token)

    def test_verify_domain_checks_dns_challenge(
        self,
        db_session: Session,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            created = client.post(
                "/api/admin/tenant/domains",
                json={"domain": "Acme.Example.com"},
            ).json()

            def _fake_records(record_name: str) -> list[str]:
                assert record_name == challenge_record_name("acme.example.com")
                return [created["verification_token"]]

            monkeypatch.setattr(
                "backend.enterprise.tenants.domains._resolve_txt_records",
                _fake_records,
            )
            res = client.post(f"/api/admin/tenant/domains/{created['id']}/verify")
            assert res.status_code == 200
            body = res.json()
            assert body["verification_status"] == "verified"
            assert body["last_error"] is None
            assert body["verified_at"] is not None
        finally:
            _current_tenant_id.reset(token)

    def test_post_invalid_domain_422(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/admin/tenant/domains",
                json={"domain": "192.168.1.1"},
            )
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)

    def test_post_collision_409(self, db_session: Session, admin_user: User) -> None:
        t1 = _seed_tenant(db_session, name="T1", slug="t1")
        t2 = _seed_tenant(db_session, name="T2", slug="t2")
        # t1 already owns the domain.
        add_domain(db_session, tenant_id=t1.id, domain="acme.example.com")
        db_session.commit()
        # t2 tries to claim it via the API.
        token = _current_tenant_id.set(t2.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/admin/tenant/domains",
                json={"domain": "acme.example.com"},
            )
            assert res.status_code == 409
        finally:
            _current_tenant_id.reset(token)

    def test_delete_round_trip(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        row = add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")
        db_session.commit()
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.delete(f"/api/admin/tenant/domains/{row.id}")
            assert res.status_code == 204
        finally:
            _current_tenant_id.reset(token)

    def test_delete_cross_tenant_404(self, db_session: Session, admin_user: User) -> None:
        # Anti-enumeration: an admin in tenant B who probes a
        # known domain id from tenant A gets the same 404 as if
        # the row didn't exist.
        t1 = _seed_tenant(db_session, name="T1", slug="t1")
        t2 = _seed_tenant(db_session, name="T2", slug="t2")
        row = add_domain(db_session, tenant_id=t1.id, domain="acme.example.com")
        db_session.commit()
        # Read before entering tenant B, where row security hides the row.
        row_id, t2_id = row.id, t2.id
        token = _current_tenant_id.set(t2_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.delete(f"/api/admin/tenant/domains/{row_id}")
            assert res.status_code == 404
        finally:
            _current_tenant_id.reset(token)

    def test_no_tenant_context_400(self, db_session: Session, admin_user: User) -> None:
        token = _current_tenant_id.set(None)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/admin/tenant/domains")
            assert res.status_code == 400
        finally:
            _current_tenant_id.reset(token)


# ---------------------------------------------------------------------------
# Public branding endpoint — Host-based resolution
# ---------------------------------------------------------------------------


class TestPublicBrandingHostResolution:
    def test_x_forwarded_host_ignored_when_proxy_trust_disabled(
        self, db_session: Session, admin_user: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # /security regression: trust_proxy_headers default False
        # means an attacker who has direct app access can NOT
        # spoof X-Forwarded-Host to serve another tenant's
        # branding. The host header is the trust anchor.
        from backend.config import settings as _settings

        monkeypatch.setattr(_settings, "trust_proxy_headers", False)
        tenant = _seed_tenant(db_session, name="Acme", display_name="Acme Inc")
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        # Attacker-controlled XFH points at the victim tenant,
        # but Host is unrelated → 404, NOT 200 with branding.
        res = client.get(
            "/api/branding",
            headers={
                "host": "attacker.example.com",
                "x-forwarded-host": "acme.example.com",
            },
        )
        assert res.status_code == 404

    def test_host_header_resolves(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session, name="Acme", display_name="Acme Inc")
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        set_branding(
            db_session,
            tenant_id=tenant.id,
            branding=BrandingSettings(logo_url="https://acme.example.com/logo.svg"),
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/branding",
            headers={"host": "acme.example.com"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["display_name"] == "Acme Inc"
        assert body["logo_url"] == "https://acme.example.com/logo.svg"

    def test_x_forwarded_host_wins_when_proxy_trust_enabled(
        self, db_session: Session, admin_user: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Behind a reverse proxy, the public Host = proxy host
        # and X-Forwarded-Host = original host. Operators that
        # opt in via trust_proxy_headers=True get XFH-based
        # resolution.
        from backend.config import settings as _settings

        monkeypatch.setattr(_settings, "trust_proxy_headers", True)
        tenant = _seed_tenant(db_session, name="Acme", display_name="Acme Inc")
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/branding",
            headers={
                "host": "internal.proxy.example.com",
                "x-forwarded-host": "acme.example.com",
            },
        )
        assert res.status_code == 200
        assert res.json()["display_name"] == "Acme Inc"

    def test_host_with_port_resolves(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session, name="Acme", display_name="Acme Inc")
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/branding",
            headers={"host": "acme.example.com:443"},
        )
        assert res.status_code == 200

    def test_host_takes_precedence_over_slug(self, db_session: Session, admin_user: User) -> None:
        # Tenant A bound to acme.example.com. Tenant B has slug
        # "ghost". A request with Host=acme.example.com AND
        # ?slug=ghost must resolve to A, not B — Host wins.
        t_a = _seed_tenant(db_session, name="A", slug="a-slug", display_name="A Display")
        _seed_tenant(db_session, name="B", slug="ghost", display_name="B Display")
        add_domain(db_session, tenant_id=t_a.id, domain="acme.example.com", verified=True)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get(
            "/api/branding",
            params={"slug": "ghost"},
            headers={"host": "acme.example.com"},
        )
        assert res.status_code == 200
        assert res.json()["display_name"] == "A Display"

    def test_unknown_host_falls_back_to_slug(self, db_session: Session, admin_user: User) -> None:
        _seed_tenant(db_session, name="Acme", slug="acme-slug", display_name="Acme")
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        # Host is unknown → fall back to slug.
        res = client.get(
            "/api/branding",
            params={"slug": "acme-slug"},
            headers={"host": "ghost.example.com"},
        )
        assert res.status_code == 200
        assert res.json()["display_name"] == "Acme"

    def test_unknown_host_no_slug_404(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", headers={"host": "ghost.example.com"})
        assert res.status_code == 404

    def test_no_host_no_slug_404(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        # TestClient still sends a Host header by default
        # (testclient.local) — but no domain row matches so
        # the endpoint must 404.
        res = client.get("/api/branding")
        assert res.status_code == 404

    def test_deleted_tenant_via_host_404(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com", verified=True)
        db_session.commit()
        tenant.status = "deleted"
        tenant.deleted_at = datetime.now(timezone.utc)
        db_session.add(tenant)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", headers={"host": "acme.example.com"})
        assert res.status_code == 404


# ---------------------------------------------------------------------------
# CASCADE on tenant delete
# ---------------------------------------------------------------------------


class TestTenantDeleteCascade:
    def test_hard_delete_cascades_domain_rows(self, db_session: Session) -> None:
        # When a tenant is hard-deleted, its domain
        # bindings must NOT outlive it — the FK CASCADE handles
        # this. Soft-delete (status='deleted') is handled by
        # the resolve_domain_by_host check above.
        tenant = _seed_tenant(db_session)
        row = add_domain(db_session, tenant_id=tenant.id, domain="acme.example.com")
        db_session.commit()
        domain_id = row.id
        db_session.delete(tenant)
        db_session.commit()
        assert db_session.get(TenantCustomDomain, domain_id) is None


# Avoid unused-import lint when types aren't directly raised in test bodies.
_ = (DomainCollisionError, InvalidDomainError)
