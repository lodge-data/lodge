"""Lodge served on a verified tenant custom domain.

The host a browser used decides which tenant's principals are admitted, which
host a session cookie is scoped to, where SSO returns, which origin passkeys
are bound to and which origin emailed links use. Every check here runs through
the real app routes with real tokens.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.config import settings
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.enterprise.tenants import domains as domain_service
from backend.enterprise.tenants.domains import (
    DomainNotVerifiedError,
    InvalidDomainError,
    add_domain,
    link_origin,
    resolve_domain_by_host,
    set_link_domain,
    validate_domain,
    verified_hostnames,
)
from backend.enterprise.tenants.request_host import (
    request_public_origin,
    resolve_request_host_tenant,
)
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.tests.support.http_fixtures import _create_user

pytestmark = pytest.mark.integration

ACME_HOST = "app.acme-example.com"
OTHER_HOST = "portal.othertenant-example.com"
PASSWORD = "test-password-1234"


def _tenant(db_session: Session, slug: str) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=slug.title(),
        slug=f"{slug}-{uuid.uuid4().hex[:6]}",
        status="active",
        settings_json={},
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant


def _user(
    db_session: Session, tenant: Tenant | None, *, is_admin: bool = False, email: str | None = None
) -> User:
    user = _create_user(
        db_session,
        email=email or f"u-{uuid.uuid4().hex[:8]}@test.local",
        is_admin=is_admin,
        password=PASSWORD,
    )
    user.tenant_id = tenant.id if tenant else None
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture(autouse=True)
def _request_sessions_use_the_test_session(session_factory) -> None:
    from backend.api.deps import set_session_factory

    set_session_factory(session_factory)


@pytest.fixture
def acme(db_session: Session) -> Tenant:
    tenant = _tenant(db_session, "acme")
    add_domain(db_session, tenant_id=tenant.id, domain=ACME_HOST, verified=True)
    db_session.commit()
    return tenant


@pytest.fixture
def other_tenant(db_session: Session) -> Tenant:
    tenant = _tenant(db_session, "other")
    add_domain(db_session, tenant_id=tenant.id, domain=OTHER_HOST, verified=True)
    db_session.commit()
    return tenant


def _bearer(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


def _request(host: str, *, forwarded: str | None = None, scheme: str = "https") -> Request:
    headers = [(b"host", host.encode())]
    if forwarded is not None:
        headers.append((b"x-forwarded-host", forwarded.encode()))
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
            "scheme": scheme,
            "server": (host, 443),
            "query_string": b"",
        }
    )


# ---------------------------------------------------------------------------
# Domain validation and resolution
# ---------------------------------------------------------------------------


class TestDomainRules:
    @pytest.mark.parametrize("value", ["ide.acme-example.com", "www.acme-example.com"])
    def test_edge_routed_first_labels_are_refused(self, value: str) -> None:
        with pytest.raises(InvalidDomainError):
            validate_domain(value)

    def test_local_tlds_need_the_explicit_flag(self, monkeypatch) -> None:
        monkeypatch.setattr(settings, "custom_domains_allow_local_tlds", False)
        for value in ("app.acme.localhost", "app.acme.test"):
            with pytest.raises(InvalidDomainError):
                validate_domain(value)
        monkeypatch.setattr(settings, "custom_domains_allow_local_tlds", True)
        assert validate_domain("app.acme.localhost") == "app.acme.localhost"
        assert validate_domain("App.Acme.test.") == "app.acme.test"
        # Only the loopback-style names: other reserved TLDs stay refused.
        with pytest.raises(InvalidDomainError):
            validate_domain("app.acme.local")

    def test_only_verified_domains_of_live_tenants_resolve(self, db_session: Session) -> None:
        live = _tenant(db_session, "live")
        gone = _tenant(db_session, "gone")
        add_domain(db_session, tenant_id=live.id, domain="pending.live-example.com")
        add_domain(db_session, tenant_id=live.id, domain="ok.live-example.com", verified=True)
        add_domain(db_session, tenant_id=gone.id, domain="ok.gone-example.com", verified=True)
        # Soft-deleted after its domain was verified: the row lingers.
        gone.status = "deleted"
        gone.deleted_at = datetime.now(timezone.utc)
        db_session.add(gone)
        db_session.commit()

        assert resolve_domain_by_host(db_session, host="pending.live-example.com") is None
        assert resolve_domain_by_host(db_session, host="ok.gone-example.com") is None
        row = resolve_domain_by_host(db_session, host="OK.live-example.com:8443")
        assert row is not None and row.tenant_id == live.id
        listed = verified_hostnames(db_session)
        assert "ok.live-example.com" in listed
        assert "pending.live-example.com" not in listed
        assert "ok.gone-example.com" not in listed


class TestRequestHost:
    def test_forwarded_host_counts_only_behind_a_trusted_proxy(
        self, monkeypatch, acme: Tenant
    ) -> None:
        monkeypatch.setattr(settings, "trust_proxy_headers", False)
        assert resolve_request_host_tenant(_request("lodge.test", forwarded=ACME_HOST)) is None

        monkeypatch.setattr(settings, "trust_proxy_headers", True)
        resolved = resolve_request_host_tenant(_request("lodge.test", forwarded=ACME_HOST))
        assert resolved is not None and resolved.tenant_id == acme.id

        # A forwarded chain is refused rather than guessed at.
        chain = f"{ACME_HOST}, evil.example.org"
        assert resolve_request_host_tenant(_request("lodge.test", forwarded=chain)) is None

    def test_lookup_runs_without_the_ambient_tenant(
        self, monkeypatch, acme: Tenant, other_tenant: Tenant
    ) -> None:
        # Row security limits tenant_custom_domains to the ambient tenant. A
        # host check made inside another tenant's request must still see the
        # domain's owner, or the gate would pass by not finding it.
        seen: list[uuid.UUID | None] = []
        real = domain_service.resolve_domain_by_host

        def spy(session, *, host):
            seen.append(get_tenant_id())
            return real(session, host=host)

        monkeypatch.setattr(domain_service, "resolve_domain_by_host", spy)
        with tenant_scope(other_tenant.id):
            resolved = resolve_request_host_tenant(_request(ACME_HOST))
        assert seen == [None]
        assert resolved is not None and resolved.tenant_id == acme.id

    def test_public_origin_never_echoes_an_unverified_host(
        self, monkeypatch, acme: Tenant
    ) -> None:
        monkeypatch.setattr(settings, "frontend_url", "https://lodge.test/")
        assert request_public_origin(_request(ACME_HOST)) == f"https://{ACME_HOST}"
        assert request_public_origin(_request("attacker.example.org")) == "https://lodge.test"


# ---------------------------------------------------------------------------
# Cross-tenant session gate
# ---------------------------------------------------------------------------


class TestHostTenantGate:
    def test_own_tenant_principal_is_admitted(
        self, client: TestClient, db_session: Session, acme: Tenant
    ) -> None:
        staff = _user(db_session, acme)
        response = client.get("/api/auth/me", headers={"Host": ACME_HOST, **_bearer(staff)})
        assert response.status_code == 200, response.text
        assert response.json()["user_id"] == str(staff.id)

    def test_other_tenants_session_is_refused(
        self, client: TestClient, db_session: Session, acme: Tenant, other_tenant: Tenant
    ) -> None:
        outsider = _user(db_session, other_tenant)
        response = client.get("/api/auth/me", headers={"Host": ACME_HOST, **_bearer(outsider)})
        assert response.status_code == 401
        assert "different organization" in response.json()["detail"]

    def test_cookie_session_is_refused_the_same_way(
        self, client: TestClient, db_session: Session, acme: Tenant, other_tenant: Tenant
    ) -> None:
        outsider = _user(db_session, other_tenant)
        client.cookies.set("access_token", tokens.issue_token_pair(outsider).access_token)
        response = client.get("/api/auth/me", headers={"Host": ACME_HOST})
        client.cookies.clear()
        assert response.status_code == 401

    def test_deployment_administrator_is_refused_on_a_tenant_domain(
        self, client: TestClient, db_session: Session, acme: Tenant
    ) -> None:
        operator = _user(db_session, None, is_admin=True)
        response = client.get("/api/auth/me", headers={"Host": ACME_HOST, **_bearer(operator)})
        assert response.status_code == 401

    def test_lodge_hosts_are_not_gated(
        self, client: TestClient, db_session: Session, acme: Tenant, other_tenant: Tenant
    ) -> None:
        outsider = _user(db_session, other_tenant)
        response = client.get("/api/auth/me", headers={"Host": "lodge.test", **_bearer(outsider)})
        assert response.status_code == 200

    def test_refresh_of_another_tenants_session_clears_cookies(
        self, client: TestClient, db_session: Session, acme: Tenant, other_tenant: Tenant
    ) -> None:
        outsider = _user(db_session, other_tenant)
        pair = tokens.issue_token_pair(outsider)
        client.cookies.set("refresh_token", pair.refresh_token)
        response = client.post("/api/auth/refresh", headers={"Host": ACME_HOST})
        client.cookies.clear()
        assert response.status_code == 401
        set_cookies = response.headers.get_list("set-cookie")
        assert any(c.startswith("access_token=") and "Max-Age=0" in c for c in set_cookies)
        assert any(c.startswith("refresh_token=") and "Max-Age=0" in c for c in set_cookies)

    def test_refresh_of_own_tenant_session_succeeds(
        self, client: TestClient, db_session: Session, acme: Tenant
    ) -> None:
        staff = _user(db_session, acme)
        client.cookies.set("refresh_token", tokens.issue_token_pair(staff).refresh_token)
        response = client.post("/api/auth/refresh", headers={"Host": ACME_HOST})
        client.cookies.clear()
        assert response.status_code == 200, response.text


# ---------------------------------------------------------------------------
# Sign-in and cookie scope
# ---------------------------------------------------------------------------


class TestSignIn:
    def test_staff_sign_in_on_the_tenant_domain(
        self, client: TestClient, db_session: Session, acme: Tenant
    ) -> None:
        staff = _user(db_session, acme)
        response = client.post(
            "/api/auth/login",
            json={"email": staff.email, "password": PASSWORD},
            headers={"Host": ACME_HOST},
        )
        assert response.status_code == 200, response.text
        assert response.json()["tenant_id"] == str(acme.id)

    def test_other_tenants_account_cannot_sign_in(
        self, client: TestClient, db_session: Session, acme: Tenant, other_tenant: Tenant
    ) -> None:
        outsider = _user(db_session, other_tenant)
        response = client.post(
            "/api/auth/login",
            json={"email": outsider.email, "password": PASSWORD},
            headers={"Host": ACME_HOST},
        )
        assert response.status_code == 403

    def test_deployment_administrator_is_never_bound_to_the_tenant(
        self, client: TestClient, db_session: Session, acme: Tenant
    ) -> None:
        operator = _user(db_session, None, is_admin=True)
        response = client.post(
            "/api/auth/login",
            json={"email": operator.email, "password": PASSWORD},
            headers={"Host": ACME_HOST},
        )
        assert response.status_code == 403
        db_session.expire_all()
        assert db_session.get(User, operator.id).tenant_id is None

    def test_an_account_without_a_tenant_is_never_joined_to_it(
        self, client: TestClient, db_session: Session, acme: Tenant
    ) -> None:
        # Membership comes from the tenant's own administrators, never from
        # which hostname (or Host header) a sign-in arrived on.
        stranger = _user(db_session, None)
        response = client.post(
            "/api/auth/login",
            json={"email": stranger.email, "password": PASSWORD},
            headers={"Host": ACME_HOST},
        )
        assert response.status_code == 403
        assert "set-cookie" not in response.headers
        db_session.expire_all()
        assert db_session.get(User, stranger.id).tenant_id is None

    def test_cookie_domain_applies_only_inside_it(
        self, client: TestClient, db_session: Session, monkeypatch, acme: Tenant
    ) -> None:
        monkeypatch.setattr(settings, "cookie_domain", "lodge.test")
        staff = _user(db_session, acme)
        on_custom = client.post(
            "/api/auth/login",
            json={"email": staff.email, "password": PASSWORD},
            headers={"Host": ACME_HOST},
        )
        assert on_custom.status_code == 200, on_custom.text
        custom_cookies = on_custom.headers.get_list("set-cookie")
        assert custom_cookies and all("Domain=" not in c for c in custom_cookies)

        lodge_user = _user(db_session, None)
        on_lodge = client.post(
            "/api/auth/login",
            json={"email": lodge_user.email, "password": PASSWORD},
            headers={"Host": "app.lodge.test"},
        )
        assert on_lodge.status_code == 200, on_lodge.text
        assert all("Domain=lodge.test" in c for c in on_lodge.headers.get_list("set-cookie"))


# ---------------------------------------------------------------------------
# SSO and passkeys
# ---------------------------------------------------------------------------


class TestSingleSignOn:
    @pytest.fixture(autouse=True)
    def _entitled(self, monkeypatch) -> None:
        monkeypatch.setattr("backend.enterprise.api.oidc.sso_entitled", lambda _s: True)
        monkeypatch.setattr("backend.enterprise.api.saml.sso_entitled", lambda _s: True)
        monkeypatch.setattr("backend.enterprise.api.saml.saml_available", lambda _s: True)
        monkeypatch.setattr(settings, "oidc_enabled", True)
        monkeypatch.setattr(settings, "saml_enabled", True)

    def test_deployment_idp_is_not_offered_on_a_tenant_domain(
        self, client: TestClient, acme: Tenant
    ) -> None:
        config = client.get("/api/auth/oidc/config", headers={"Host": ACME_HOST})
        assert config.json() == {
            "oidc_enabled": False,
            "provider_name": None,
            "microsoft_enabled": False,
            "google_enabled": False,
        }
        authorize = client.get(
            "/api/auth/oidc/authorize", headers={"Host": ACME_HOST}, follow_redirects=False
        )
        assert authorize.status_code == 404
        assert client.get("/api/auth/oidc/config", headers={"Host": "lodge.test"}).json()[
            "oidc_enabled"
        ]

    def test_tenant_idp_returns_to_the_tenant_domain(
        self, client: TestClient, monkeypatch, acme: Tenant
    ) -> None:
        captured: dict[str, object] = {}

        class _Config:
            enabled = True
            provider_name = "Acme SSO"

        class _Provider:
            async def authorize_redirect_for_tenant(
                self, request, tenant_id, oauth, *, redirect_uri
            ):
                from fastapi.responses import RedirectResponse

                captured.update(tenant_id=tenant_id, redirect_uri=redirect_uri)
                return RedirectResponse("https://idp.example/authorize")

        monkeypatch.setattr(
            "backend.enterprise.tenants.oidc_service.get_config", lambda _s, *, tenant_id: _Config()
        )
        monkeypatch.setattr(
            "backend.enterprise.tenants.oidc_service.get_tenant_oauth", lambda _c: object()
        )
        monkeypatch.setattr("backend.enterprise.api.oidc._oidc_provider", _Provider())
        response = client.get(
            "/api/auth/oidc/authorize?next=/projects",
            headers={"Host": ACME_HOST, "X-Forwarded-Proto": "https"},
            follow_redirects=False,
        )
        assert response.status_code in (302, 307), response.text
        assert captured["tenant_id"] == acme.id
        assert str(captured["redirect_uri"]).endswith(f"://{ACME_HOST}/api/auth/oidc/callback")

    def test_callback_for_another_tenant_is_refused(
        self, client: TestClient, monkeypatch, acme: Tenant, other_tenant: Tenant
    ) -> None:
        async def _callback(request, *, tenant_id=None, tenant_oauth=None):
            raise AssertionError("the identity must not be exchanged on the wrong domain")

        class _Provider:
            handle_callback = staticmethod(_callback)

        monkeypatch.setattr("backend.enterprise.api.oidc._oidc_provider", _Provider())
        monkeypatch.setattr(
            "backend.enterprise.tenants.oidc_service.get_config", lambda _s, *, tenant_id: None
        )

        # The sign-in was started for the other tenant; its session cookie
        # then reaches Acme's callback.
        @client.app.get("/__test/start-other")
        async def _start(request: Request):  # pragma: no cover - helper route
            request.session["_oidc_tenant_id"] = str(other_tenant.id)
            return {}

        client.get("/__test/start-other", headers={"Host": ACME_HOST})
        response = client.get(
            "/api/auth/oidc/callback", headers={"Host": ACME_HOST}, follow_redirects=False
        )
        assert response.status_code == 403

    def test_saml_is_not_offered_on_a_tenant_domain(
        self, client: TestClient, acme: Tenant
    ) -> None:
        config = client.get("/api/auth/saml/config", headers={"Host": ACME_HOST})
        assert config.json()["saml_enabled"] is False
        login = client.get(
            "/api/auth/saml/login", headers={"Host": ACME_HOST}, follow_redirects=False
        )
        assert login.status_code == 404


class TestPasskeyOrigin:
    def test_passkeys_bind_to_the_tenant_domain(self, monkeypatch, acme: Tenant) -> None:
        from backend.api.auth.webauthn import _origin_from_request

        monkeypatch.setattr(settings, "frontend_url", "https://lodge.test")
        custom = asyncio.run(_origin_from_request(_request(ACME_HOST)))
        lodge = asyncio.run(_origin_from_request(_request("lodge.test")))
        assert custom == f"https://{ACME_HOST}"
        assert lodge == "https://lodge.test"


# ---------------------------------------------------------------------------
# Emailed links
# ---------------------------------------------------------------------------


class TestEmailLinkDomain:
    def test_links_use_the_chosen_verified_domain(
        self, db_session: Session, monkeypatch, acme: Tenant
    ) -> None:
        monkeypatch.setattr(settings, "frontend_url", "https://lodge.test")
        assert link_origin(acme.id) == "https://lodge.test"

        row = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert row is not None
        set_link_domain(db_session, tenant_id=acme.id, domain_id=row.id, enabled=True)
        db_session.commit()
        assert link_origin(acme.id) == f"https://{ACME_HOST}"
        assert link_origin(None) == "https://lodge.test"

        from backend.core.auth.password_setup import absolute_password_setup_url
        from backend.modules.guests.emails import guest_link_url

        assert absolute_password_setup_url("/set-password?token=t", tenant_id=acme.id) == (
            f"https://{ACME_HOST}/set-password?token=t"
        )
        assert guest_link_url("exapp_x", "s", tenant_id=acme.id).startswith(
            f"https://{ACME_HOST}/a/exapp_x#"
        )

    def test_one_link_domain_per_tenant_and_only_verified(
        self, db_session: Session, acme: Tenant
    ) -> None:
        second = add_domain(
            db_session, tenant_id=acme.id, domain="staff.acme-example.com", verified=True
        )
        pending = add_domain(db_session, tenant_id=acme.id, domain="new.acme-example.com")
        first = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert first is not None
        set_link_domain(db_session, tenant_id=acme.id, domain_id=first.id, enabled=True)
        set_link_domain(db_session, tenant_id=acme.id, domain_id=second.id, enabled=True)
        db_session.commit()
        db_session.refresh(first)
        assert first.use_for_links is False and second.use_for_links is True
        with pytest.raises(DomainNotVerifiedError):
            set_link_domain(db_session, tenant_id=acme.id, domain_id=pending.id, enabled=True)

    def test_failed_reverification_drops_the_link_domain(
        self, db_session: Session, acme: Tenant
    ) -> None:
        row = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert row is not None
        set_link_domain(db_session, tenant_id=acme.id, domain_id=row.id, enabled=True)
        domain_service.check_domain_challenge(
            db_session, tenant_id=acme.id, domain_id=row.id, resolver=lambda _name: ["nope"]
        )
        db_session.commit()
        assert row.verification_status == "failed" and row.use_for_links is False

    def test_admin_endpoint_toggles_email_links(
        self, client: TestClient, db_session: Session, monkeypatch, acme: Tenant
    ) -> None:
        proved: list[str] = []

        async def _served(domain: str) -> None:
            proved.append(domain)

        monkeypatch.setattr(
            "backend.enterprise.api.admin_tenant_domains.prove_domain_serves_lodge", _served
        )
        admin = _user(db_session, acme, is_admin=True)
        row = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert row is not None
        response = client.put(
            f"/api/admin/tenant/domains/{row.id}/email-links",
            json={"enabled": True},
            headers=_bearer(admin),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["use_for_links"] is True
        assert proved == [ACME_HOST]
        assert "routing_target" in body

        pending = add_domain(db_session, tenant_id=acme.id, domain="new.acme-example.com")
        db_session.commit()
        refused = client.put(
            f"/api/admin/tenant/domains/{pending.id}/email-links",
            json={"enabled": True},
            headers=_bearer(admin),
        )
        assert refused.status_code == 409


def test_reconciler_listing_prints_verified_names(
    db_session: Session, monkeypatch, capsys, acme: Tenant
) -> None:
    from backend.scripts.ops import custom_domain_hosts

    monkeypatch.setattr(
        custom_domain_hosts, "create_engine", lambda *_a, **_k: db_session.get_bind()
    )
    monkeypatch.setattr(custom_domain_hosts, "Session", lambda _engine: db_session)
    monkeypatch.setattr(type(db_session.get_bind()), "dispose", lambda self: None, raising=False)
    assert custom_domain_hosts.main() == 0
    assert ACME_HOST in capsys.readouterr().out.splitlines()


class TestEmailLinkDomainProof:
    def test_links_are_refused_for_a_domain_that_does_not_answer_as_lodge(
        self, client: TestClient, db_session: Session, monkeypatch, acme: Tenant
    ) -> None:
        from lodge_egress import EgressError

        async def _unreachable(url: str, **_kwargs):
            raise EgressError("connection refused")

        monkeypatch.setattr("lodge_egress.fetch_public_url", _unreachable)
        admin = _user(db_session, acme, is_admin=True)
        row = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert row is not None
        response = client.put(
            f"/api/admin/tenant/domains/{row.id}/email-links",
            json={"enabled": True},
            headers=_bearer(admin),
        )
        assert response.status_code == 409
        db_session.expire_all()
        assert db_session.get(type(row), row.id).use_for_links is False

    def test_proof_round_trip_and_forged_answers(self, monkeypatch, acme: Tenant) -> None:
        captured: dict[str, str] = {}

        async def _lodge_answers(url: str, **_kwargs):
            nonce = url.rsplit("/", 1)[-1]
            captured["nonce"] = nonce
            return json.dumps(
                {"proof": domain_service.domain_proof(ACME_HOST, nonce)}
            ).encode(), "application/json"

        monkeypatch.setattr("lodge_egress.fetch_public_url", _lodge_answers)
        asyncio.run(domain_service.prove_domain_serves_lodge(ACME_HOST))
        assert captured["nonce"] and len(captured["nonce"]) == 32

        async def _impostor(url: str, **_kwargs):
            return json.dumps({"proof": "0" * 64}).encode(), "application/json"

        monkeypatch.setattr("lodge_egress.fetch_public_url", _impostor)
        with pytest.raises(domain_service.DomainNotServedError):
            asyncio.run(domain_service.prove_domain_serves_lodge(ACME_HOST))

    def test_proof_endpoint_answers_only_on_a_verified_domain(
        self, client: TestClient, acme: Tenant
    ) -> None:
        nonce = "a" * 32
        answered = client.get(f"/api/custom-domain-proof/{nonce}", headers={"Host": ACME_HOST})
        assert answered.status_code == 200
        assert answered.json() == {"proof": domain_service.domain_proof(ACME_HOST, nonce)}
        assert (
            client.get(
                f"/api/custom-domain-proof/{nonce}", headers={"Host": "lodge.test"}
            ).status_code
            == 404
        )
        assert (
            client.get(
                "/api/custom-domain-proof/not-hex", headers={"Host": ACME_HOST}
            ).status_code
            == 404
        )


class TestDailyRecheck:
    def test_a_missing_record_unverifies_only_on_the_second_check(
        self, db_session: Session, acme: Tenant
    ) -> None:
        import dns.resolver

        row = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert row is not None
        row.use_for_links = True

        def gone(_name):
            raise dns.resolver.NXDOMAIN()

        assert domain_service.recheck_verified_domain(db_session, row, resolver=gone) == "warned"
        assert row.verification_status == "verified" and row.use_for_links is True
        assert (
            domain_service.recheck_verified_domain(db_session, row, resolver=gone) == "unverified"
        )
        assert row.verification_status == "failed" and row.use_for_links is False
        assert resolve_domain_by_host(db_session, host=ACME_HOST) is None

    def test_a_restored_record_clears_the_warning(
        self, db_session: Session, acme: Tenant
    ) -> None:
        row = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert row is not None
        assert (
            domain_service.recheck_verified_domain(db_session, row, resolver=lambda _n: [])
            == "warned"
        )
        token = row.verification_token
        assert (
            domain_service.recheck_verified_domain(db_session, row, resolver=lambda _n: [token])
            == "ok"
        )
        assert row.last_error is None
        assert (
            domain_service.recheck_verified_domain(db_session, row, resolver=lambda _n: [])
            == "warned"
        )
        assert row.verification_status == "verified"

    def test_a_resolver_outage_never_unverifies(
        self, db_session: Session, acme: Tenant
    ) -> None:
        import dns.exception

        row = resolve_domain_by_host(db_session, host=ACME_HOST)
        assert row is not None

        def timeout(_name):
            raise dns.exception.Timeout()

        for _ in range(3):
            assert (
                domain_service.recheck_verified_domain(db_session, row, resolver=timeout)
                == "inconclusive"
            )
        assert row.verification_status == "verified" and row.last_error is None

    def test_the_recheck_is_scheduled_daily(self) -> None:
        from backend.core.ops.scheduled_tasks.registry import get_registry

        names = {task.name for task in get_registry()}
        assert "custom_domain_recheck_daily" in names
