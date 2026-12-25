"""Integration tests for per-tenant branding."""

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
from backend.enterprise.api.admin_branding import admin_router, public_router
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.branding import (
    BRANDING_KEY,
    BrandingSettings,
    InvalidBrandingError,
    get_branding,
    get_public_branding,
    set_branding,
)

pytestmark = pytest.mark.integration


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User, *, tenant_id: uuid.UUID | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(admin_router, prefix="/api")
    app.include_router(public_router, prefix="/api")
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
    settings: dict | None = None,
    deleted: bool = False,
) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=name,
        slug=slug,
        display_name=display_name,
        status="deleted" if deleted else "active",
        settings_json=settings or {},
        deleted_at=datetime.now(timezone.utc) if deleted else None,
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant


# ---------------------------------------------------------------------------
# BrandingSettings — pydantic validators
# ---------------------------------------------------------------------------


class TestPublicBrandingReadModel:
    def test_extra_fields_rejected(self) -> None:
        # Regression: a future maintainer that does
        # `PublicBrandingRead(**branding.model_dump())` must
        # NOT silently leak admin-only fields if BrandingSettings
        # later grows one. extra="forbid" makes the call raise.
        from pydantic import ValidationError as _VE

        from backend.modules.tenants.branding import PublicBrandingRead

        with pytest.raises(_VE):
            PublicBrandingRead(
                display_name="x",
                logo_url=None,
                primary_color=None,
                accent_color=None,
                support_email=None,
                admin_only_field="leak",  # type: ignore[call-arg]
            )


class TestBrandingSettingsValidator:
    def test_empty_round_trip(self) -> None:
        b = BrandingSettings()
        assert b.display_name is None
        assert b.logo_url is None
        assert b.primary_color is None

    def test_hex_3_digit_accepted(self) -> None:
        b = BrandingSettings(primary_color="#fff")
        assert b.primary_color == "#fff"

    def test_hex_6_digit_lowercased(self) -> None:
        b = BrandingSettings(primary_color="#AABBCC")
        assert b.primary_color == "#aabbcc"

    def test_hex_with_alpha_accepted(self) -> None:
        b = BrandingSettings(primary_color="#aabbcc80")
        assert b.primary_color == "#aabbcc80"

    def test_named_color_rejected(self) -> None:
        # /security: named colors aren't allowlisted — a tight
        # allowlist makes future render-into-CSS paths safe by
        # construction.
        with pytest.raises(Exception):
            BrandingSettings(primary_color="red")

    def test_css_injection_rejected(self) -> None:
        for bad in ("#fff; }", "url(evil)", "expression(alert(1))"):
            with pytest.raises(Exception):
                BrandingSettings(primary_color=bad)

    def test_logo_url_https_passes(self) -> None:
        b = BrandingSettings(logo_url="https://acme.example.com/logo.png")
        assert b.logo_url == "https://acme.example.com/logo.png"

    def test_logo_url_javascript_rejected(self) -> None:
        # /security regression: javascript: in <img src=...>
        # would fire on render. Reject at the validator
        # boundary so it can't reach the DB.
        with pytest.raises(Exception):
            BrandingSettings(logo_url="javascript:alert(1)")

    def test_logo_url_data_rejected(self) -> None:
        with pytest.raises(Exception):
            BrandingSettings(logo_url="data:image/svg+xml,<svg/>")

    def test_logo_url_file_rejected(self) -> None:
        with pytest.raises(Exception):
            BrandingSettings(logo_url="file:///etc/passwd")

    def test_logo_url_aws_imds_rejected(self) -> None:
        # /security regression: a future server-side render path
        # (PDF export, OG image, email template) would turn the
        # logo_url into a full SSRF probe. Reject IP literals
        # against private / loopback / link-local at the write
        # boundary so the stored value is safe regardless of how
        # it's later consumed.
        for bad in (
            "http://169.254.169.254/latest/meta-data/",  # AWS IMDS
            "http://127.0.0.1/admin",
            "http://10.0.0.1/internal",
            "http://192.168.1.1/router",
            "http://[::1]/loopback",
        ):
            with pytest.raises(Exception):
                BrandingSettings(logo_url=bad)

    def test_logo_url_public_ip_accepted(self) -> None:
        # Public IPs (CDN edge nodes) must still pass.
        b = BrandingSettings(logo_url="https://1.1.1.1/logo.png")
        assert b.logo_url == "https://1.1.1.1/logo.png"

    def test_support_email_valid_passes(self) -> None:
        b = BrandingSettings(support_email="alice@example.com")
        assert b.support_email == "alice@example.com"

    def test_support_email_garbage_rejected(self) -> None:
        # Header-injection / SQL fragment / "; DROP TABLE" all
        # rejected at the validator boundary.
        for bad in ("not-an-email", "alice@", "@example.com", "alice; DROP"):
            with pytest.raises(Exception):
                BrandingSettings(support_email=bad)

    def test_support_email_xss_shapes_rejected(self) -> None:
        # /security: tightened regex rejects HTML / XSS
        # payload characters at the validator boundary so a
        # future render-as-HTML path (HTML email digest, etc.)
        # can't fire on stored data.
        for bad in (
            'a"b@example.com',
            "a<script>@example.com",
            "alice+<tag>@example.com",
            "a@example.<script>",
            "a@example.c",  # 1-char TLD
        ):
            with pytest.raises(Exception):
                BrandingSettings(support_email=bad)

    def test_display_name_strips_control_chars(self) -> None:
        b = BrandingSettings(display_name="Acme\nLab\x00Inc")
        assert b.display_name == "AcmeLabInc"

    def test_support_email_strips_control_chars(self) -> None:
        b = BrandingSettings(support_email="alice\n@example.com")
        assert b.support_email == "alice@example.com"


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestService:
    def test_get_branding_empty_when_unset(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        b = get_branding(db_session, tenant_id=tenant.id)
        # Empty BrandingSettings round-trips with all-None.
        assert b.display_name is None
        assert b.logo_url is None

    def test_set_then_get_round_trip(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session)
        set_branding(
            db_session,
            tenant_id=tenant.id,
            branding=BrandingSettings(
                display_name="Acme Lab",
                logo_url="https://acme.example.com/logo.svg",
                primary_color="#336699",
            ),
        )
        db_session.commit()
        b = get_branding(db_session, tenant_id=tenant.id)
        assert b.display_name == "Acme Lab"
        assert b.logo_url == "https://acme.example.com/logo.svg"
        assert b.primary_color == "#336699"

    def test_branding_does_not_break_quota_lookup(self, db_session: Session) -> None:
        # Regression: TenantSettings has extra="forbid". Writing
        # branding into settings_json must NOT cause parse_settings
        # to raise — that would silently degrade every quota check
        # to default_on_error and ERROR-spam the logs.
        from backend.modules.tenants.settings import (
            get_tenant_quota,
            is_feature_enabled,
            parse_settings,
        )

        tenant = _seed_tenant(
            db_session,
            settings={"max_users": 50, "feature_flags": {"a.b": True}},
        )
        set_branding(
            db_session,
            tenant_id=tenant.id,
            branding=BrandingSettings(display_name="Acme Lab"),
        )
        db_session.commit()
        db_session.refresh(tenant)
        # parse_settings must accept the row without raising.
        parsed = parse_settings(tenant.settings_json)
        assert parsed.max_users == 50
        assert parsed.feature_flags == {"a.b": True}
        # And the fail-soft helpers must return the stored values,
        # not their defaults.
        assert get_tenant_quota(db_session, tenant.id, "max_users") == 50
        assert is_feature_enabled(db_session, tenant.id, "a.b") is True

    def test_set_preserves_other_settings_keys(self, db_session: Session) -> None:
        # An admin who already configured tenant settings under
        # other keys (e.g. 'description') must NOT lose them
        # when branding is set.
        tenant = _seed_tenant(
            db_session,
            settings={"description": "Acme is a research lab", "other_key": 42},
        )
        set_branding(
            db_session,
            tenant_id=tenant.id,
            branding=BrandingSettings(display_name="Acme"),
        )
        db_session.commit()
        db_session.refresh(tenant)
        assert tenant.settings_json["description"] == "Acme is a research lab"
        assert tenant.settings_json["other_key"] == 42
        assert tenant.settings_json[BRANDING_KEY]["display_name"] == "Acme"

    def test_set_unknown_tenant_raises(self, db_session: Session) -> None:
        with pytest.raises(LookupError):
            set_branding(
                db_session,
                tenant_id=uuid.uuid4(),
                branding=BrandingSettings(),
            )

    def test_set_deleted_tenant_raises(self, db_session: Session) -> None:
        # Don't quietly bring a tombstoned tenant's settings
        # back to life.
        tenant = _seed_tenant(db_session, deleted=True)
        with pytest.raises(LookupError):
            set_branding(
                db_session,
                tenant_id=tenant.id,
                branding=BrandingSettings(display_name="Resurrected"),
            )

    def test_get_recovers_from_jsonb_drift(self, db_session: Session) -> None:
        # Operator hand-edited the row to a non-dict branding
        # value. get_branding must NOT crash; returns empty.
        tenant = _seed_tenant(
            db_session,
            settings={BRANDING_KEY: "not-a-dict"},
        )
        b = get_branding(db_session, tenant_id=tenant.id)
        assert b.display_name is None

    def test_get_recovers_from_invalid_branding_payload(self, db_session: Session) -> None:
        # JSONB has a dict but with a malformed primary_color.
        # Return empty rather than 500ing.
        tenant = _seed_tenant(
            db_session,
            settings={BRANDING_KEY: {"primary_color": "not-hex"}},
        )
        b = get_branding(db_session, tenant_id=tenant.id)
        assert b.primary_color is None


# ---------------------------------------------------------------------------
# Public branding resolver
# ---------------------------------------------------------------------------


class TestPublicBranding:
    def test_resolves_by_slug(self, db_session: Session) -> None:
        tenant = _seed_tenant(db_session, name="Acme", slug="acme", display_name="Acme Inc")
        set_branding(
            db_session,
            tenant_id=tenant.id,
            branding=BrandingSettings(
                logo_url="https://acme.example.com/logo.svg",
                primary_color="#336699",
            ),
        )
        db_session.commit()
        result = get_public_branding(db_session, slug="acme")
        assert result is not None
        # Falls back through tenant.display_name.
        assert result.display_name == "Acme Inc"
        assert result.logo_url == "https://acme.example.com/logo.svg"
        assert result.primary_color == "#336699"

    def test_unknown_slug_returns_none(self, db_session: Session) -> None:
        assert get_public_branding(db_session, slug="ghost") is None

    def test_deleted_tenant_returns_none(self, db_session: Session) -> None:
        # Deleted tenants must NOT surface via the public
        # endpoint — same anti-enumeration story as the rest
        # of the admin surface, but here it's also defending
        # the post-deletion privacy of an org's logo.
        _seed_tenant(db_session, slug="gone", deleted=True)
        assert get_public_branding(db_session, slug="gone") is None

    def test_empty_slug_returns_none(self, db_session: Session) -> None:
        assert get_public_branding(db_session, slug="") is None
        assert get_public_branding(db_session, slug="   ") is None

    def test_falls_back_to_tenant_display_name(self, db_session: Session) -> None:
        _seed_tenant(db_session, slug="acme", display_name="Acme Display")
        # No branding overrides set.
        result = get_public_branding(db_session, slug="acme")
        assert result is not None
        assert result.display_name == "Acme Display"

    def test_falls_back_to_tenant_name(self, db_session: Session) -> None:
        # Neither branding.display_name nor tenant.display_name
        # set — fall through to tenant.name (always present).
        _seed_tenant(db_session, name="Acme Co", slug="acme", display_name=None)
        result = get_public_branding(db_session, slug="acme")
        assert result is not None
        assert result.display_name == "Acme Co"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


class TestAdminBrandingEndpoint:
    def test_get_empty_branding_200(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/admin/tenant/branding")
            assert res.status_code == 200
            body = res.json()
            assert body["display_name"] is None
        finally:
            _current_tenant_id.reset(token)

    def test_put_round_trip(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.put(
                "/api/admin/tenant/branding",
                json={
                    "display_name": "Acme Lab",
                    "logo_url": "https://acme.example.com/logo.svg",
                    "primary_color": "#336699",
                    "accent_color": "#FF8800",
                },
            )
            assert res.status_code == 200
            body = res.json()
            assert body["display_name"] == "Acme Lab"
            assert body["primary_color"] == "#336699"
            assert body["accent_color"] == "#ff8800"  # lowercased
            # Re-GET confirms persistence.
            res2 = client.get("/api/admin/tenant/branding")
            assert res2.json()["display_name"] == "Acme Lab"
        finally:
            _current_tenant_id.reset(token)

    def test_put_javascript_url_422(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.put(
                "/api/admin/tenant/branding",
                json={"logo_url": "javascript:alert(1)"},
            )
            # Pydantic validator catches it as 422.
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)

    def test_put_invalid_color_422(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session)
        token = _current_tenant_id.set(tenant.id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.put(
                "/api/admin/tenant/branding",
                json={"primary_color": "red"},
            )
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)

    def test_no_tenant_context_400(self, db_session: Session, admin_user: User) -> None:
        # contextvar None → no tenant scope → can't write.
        token = _current_tenant_id.set(None)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/admin/tenant/branding")
            assert res.status_code == 400
        finally:
            _current_tenant_id.reset(token)


class TestPublicBrandingEndpoint:
    def test_unauth_get_resolves_by_slug(self, db_session: Session, admin_user: User) -> None:
        tenant = _seed_tenant(db_session, slug="acme", display_name="Acme Inc")
        set_branding(
            db_session,
            tenant_id=tenant.id,
            branding=BrandingSettings(logo_url="https://acme.example.com/logo.svg"),
        )
        db_session.commit()
        _bind_session(db_session)
        # NO admin user — the public endpoint shouldn't require it.
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "acme"})
        assert res.status_code == 200
        body = res.json()
        assert body["logo_url"] == "https://acme.example.com/logo.svg"
        assert body["display_name"] == "Acme Inc"

    def test_unknown_slug_404(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "ghost"})
        assert res.status_code == 404

    def test_deleted_tenant_404(self, db_session: Session, admin_user: User) -> None:
        _seed_tenant(db_session, slug="gone", deleted=True)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "gone"})
        assert res.status_code == 404

    def test_oversized_slug_422(self, db_session: Session, admin_user: User) -> None:
        # Pydantic max_length=64 catches before reaching the DB.
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "x" * 100})
        assert res.status_code == 422


# Used to silence unused-import lint when InvalidBrandingError
# isn't directly raised in test bodies.
_ = InvalidBrandingError
