"""Integration tests for per-user theme preferences."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.user.theme import router as user_theme_router
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import _current_tenant_id
from backend.enterprise.api.admin_branding import (
    public_router as branding_public_router,
)
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.branding import (
    BrandingSettings,
    PublicBrandingRead,
    set_branding,
)
from backend.modules.tenants.themes import (
    ALLOWED_THEMES,
    InvalidThemeError,
    ThemeAccessDeniedError,
    ThemePreference,
    get_user_theme,
    set_user_theme,
)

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
    app.include_router(user_theme_router, prefix="/api")
    app.include_router(branding_public_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=authed_user.is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    return app


def _seed_tenant(
    db_session: Session,
    *,
    name: str = "Acme",
    slug: str = "acme",
    display_name: str | None = None,
) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=name,
        slug=slug,
        display_name=display_name,
        status="active",
        settings_json={},
        deleted_at=None,
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant


# ---------------------------------------------------------------------------
# ThemePreference validator
# ---------------------------------------------------------------------------


class TestThemePreferenceValidator:
    def test_none_round_trip(self) -> None:
        p = ThemePreference()
        assert p.theme_preference is None

    def test_light_dark_system_accepted(self) -> None:
        for v in ("light", "dark", "system"):
            assert ThemePreference(theme_preference=v).theme_preference == v

    def test_uppercase_normalized(self) -> None:
        # Defense-in-depth: a frontend that sends "Light" should
        # round-trip rather than 422 — but the canonical storage
        # is lowercase.
        assert ThemePreference(theme_preference="LIGHT").theme_preference == "light"

    def test_unknown_value_rejected(self) -> None:
        for bad in ("ultraviolet", "DARK MODE", "high-contrast", ""):
            with pytest.raises(Exception):
                ThemePreference(theme_preference=bad)

    def test_non_string_rejected(self) -> None:
        # /simplify regression: mode="before" must NOT pass non-
        # string values through to Pydantic's lax-mode coercion
        # which would silently stringify ``0`` to ``"0"`` and
        # raise on the allowlist with a confusing error. Reject
        # non-string non-None at the validator boundary.
        for bad in (0, 1, True, False, [], {}):
            with pytest.raises(Exception):
                ThemePreference(theme_preference=bad)  # type: ignore[arg-type]

    def test_allowed_themes_pinned(self) -> None:
        # Regression: a future maintainer that adds a new theme
        # MUST update both the validator + this test. The
        # frozenset shape pin keeps the exposed API surface
        # explicit.
        assert ALLOWED_THEMES == frozenset({"light", "dark", "system"})


# ---------------------------------------------------------------------------
# BrandingSettings.default_theme validator
# ---------------------------------------------------------------------------


class TestBrandingDefaultTheme:
    def test_none_default(self) -> None:
        assert BrandingSettings().default_theme is None

    def test_light_dark_accepted(self) -> None:
        assert BrandingSettings(default_theme="light").default_theme == "light"
        assert BrandingSettings(default_theme="dark").default_theme == "dark"

    def test_system_rejected_at_tenant_default(self) -> None:
        # Tenant default of "system" is meaningless — it's the
        # absence of a default. Pinned to light/dark only. The
        # broad ``Exception`` catch matches the existing test
        # convention because Pydantic wraps validator-raised
        # exceptions in ValidationError.
        with pytest.raises(Exception):
            BrandingSettings(default_theme="system")

    def test_uppercase_normalized(self) -> None:
        assert BrandingSettings(default_theme="LIGHT").default_theme == "light"

    def test_unknown_rejected(self) -> None:
        with pytest.raises(Exception):
            BrandingSettings(default_theme="sepia")

    def test_non_string_rejected(self) -> None:
        # /security regression: non-string non-None inputs must
        # NOT bypass the allowlist via Pydantic's lax-mode
        # coercion. Mirrors the user-side ThemePreference guard.
        for bad in (0, 1, True, False, [], {}):
            with pytest.raises(Exception):
                BrandingSettings(default_theme=bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestService:
    def test_get_unset_returns_none(self, db_session: Session, admin_user: User) -> None:
        p = get_user_theme(db_session, user_id=admin_user.id)
        assert p.theme_preference is None

    def test_set_then_get_round_trip(self, db_session: Session, admin_user: User) -> None:
        set_user_theme(
            db_session,
            user_id=admin_user.id,
            pref=ThemePreference(theme_preference="dark"),
        )
        db_session.commit()
        assert get_user_theme(db_session, user_id=admin_user.id).theme_preference == "dark"

    def test_clear_resets_to_none(self, db_session: Session, admin_user: User) -> None:
        # First set, then clear with theme_preference=None — the
        # column goes NULL so the user falls back to the tenant
        # default again.
        set_user_theme(
            db_session,
            user_id=admin_user.id,
            pref=ThemePreference(theme_preference="dark"),
        )
        set_user_theme(db_session, user_id=admin_user.id, pref=ThemePreference())
        db_session.commit()
        assert get_user_theme(db_session, user_id=admin_user.id).theme_preference is None

    def test_get_recovers_from_invalid_db_value(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Hand-edited row carries a stale schema value. Service
        # treats it as None rather than 500'ing.
        admin_user.theme_preference = "ultraviolet"
        db_session.add(admin_user)
        db_session.commit()
        assert get_user_theme(db_session, user_id=admin_user.id).theme_preference is None

    def test_set_unknown_user_raises(self, db_session: Session) -> None:
        with pytest.raises(LookupError):
            set_user_theme(
                db_session,
                user_id=uuid.uuid4(),
                pref=ThemePreference(theme_preference="dark"),
            )

    def test_set_inactive_user_raises_access_denied(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Deactivated mid-session → 403 not 404. Distinct exception
        # so the endpoint maps to the right status code.
        admin_user.is_active = False
        db_session.add(admin_user)
        db_session.commit()
        with pytest.raises(ThemeAccessDeniedError):
            set_user_theme(
                db_session,
                user_id=admin_user.id,
                pref=ThemePreference(theme_preference="dark"),
            )


# ---------------------------------------------------------------------------
# User-prefs endpoints
# ---------------------------------------------------------------------------


class TestUserThemeEndpoints:
    def test_get_unset_200(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/users/me/theme")
        assert res.status_code == 200
        assert res.json() == {"theme_preference": None}

    def test_patch_then_get_round_trip(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.patch(
            "/api/users/me/theme",
            json={"theme_preference": "dark"},
        )
        assert res.status_code == 200
        assert res.json() == {"theme_preference": "dark"}
        # Re-GET confirms persistence.
        res2 = client.get("/api/users/me/theme")
        assert res2.json() == {"theme_preference": "dark"}

    def test_patch_clear_persists_null(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        client.patch("/api/users/me/theme", json={"theme_preference": "dark"})
        # Now clear via explicit null.
        res = client.patch("/api/users/me/theme", json={"theme_preference": None})
        assert res.status_code == 200
        assert res.json() == {"theme_preference": None}

    def test_patch_invalid_theme_422(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.patch(
            "/api/users/me/theme",
            json={"theme_preference": "ultraviolet"},
        )
        assert res.status_code == 422

    def test_patch_extra_field_ignored(self, db_session: Session, admin_user: User) -> None:
        # Pydantic default is to ignore unknown fields. A future
        # maintainer that wants to lock the surface can flip
        # extra="forbid", but the current contract is permissive
        # so this test pins the behavior explicitly.
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.patch(
            "/api/users/me/theme",
            json={"theme_preference": "light", "is_admin": True},
        )
        assert res.status_code == 200
        assert "is_admin" not in res.json()

    def test_cross_user_isolation(
        self, db_session: Session, admin_user: User, normal_user: User
    ) -> None:
        # User A sets dark. User B's GET must NOT see it.
        _bind_session(db_session)
        client_a = TestClient(_make_app(admin_user))
        client_a.patch("/api/users/me/theme", json={"theme_preference": "dark"})
        client_b = TestClient(_make_app(normal_user))
        res = client_b.get("/api/users/me/theme")
        assert res.json() == {"theme_preference": None}

    def test_service_account_principal_403(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(user_theme_router, prefix="/api")
        from backend.api.auth import get_current_user

        def _stub_sa() -> AuthUser:
            return AuthUser(
                user_id=str(uuid.uuid4()),
                email="svc-x@service.lodge.local",
                display_name="svc-x",
                is_admin=False,
                principal_kind="service_account",
            )

        app.dependency_overrides[get_current_user] = _stub_sa
        client = TestClient(app)
        res = client.get("/api/users/me/theme")
        assert res.status_code == 403

    def test_inactive_user_patch_returns_403(self, db_session: Session, admin_user: User) -> None:
        # /simplify regression: a mid-session deactivation must
        # surface as 403 (caller authenticated, not permitted)
        # not 404 (not found). The user row is still resolvable.
        admin_user.is_active = False
        db_session.add(admin_user)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.patch(
            "/api/users/me/theme",
            json={"theme_preference": "dark"},
        )
        assert res.status_code == 403


# ---------------------------------------------------------------------------
# Public branding surfaces default_theme
# ---------------------------------------------------------------------------


class TestPublicBrandingDefaultTheme:
    def test_default_theme_surfaces_via_public_endpoint(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant = _seed_tenant(db_session, name="Acme", slug="acme")
        token = _current_tenant_id.set(tenant.id)
        try:
            set_branding(
                db_session,
                tenant_id=tenant.id,
                branding=BrandingSettings(default_theme="dark"),
            )
            db_session.commit()
        finally:
            _current_tenant_id.reset(token)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "acme"})
        assert res.status_code == 200
        assert res.json()["default_theme"] == "dark"

    def test_default_theme_absent_when_unset(self, db_session: Session, admin_user: User) -> None:
        _seed_tenant(db_session, name="Acme", slug="acme")
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "acme"})
        assert res.status_code == 200
        assert res.json()["default_theme"] is None

    def test_public_branding_read_extras_forbid_pins_field_set(self) -> None:
        # Regression: PublicBrandingRead is extras=forbid. The
        # fields below are the locked public set; anything outside
        # fails loudly so an admin-only field can't sneak through a
        # future copy-paste call site.
        ok = PublicBrandingRead(
            display_name="x",
            logo_url=None,
            primary_color=None,
            accent_color=None,
            background_color=None,
            foreground_color=None,
            card_color=None,
            muted_color=None,
            border_color=None,
            destructive_color=None,
            support_email=None,
            default_theme="light",
            default_locale=None,
        )
        assert ok.default_theme == "light"
        with pytest.raises(Exception):
            PublicBrandingRead(
                display_name="x",
                logo_url=None,
                primary_color=None,
                accent_color=None,
                background_color=None,
                foreground_color=None,
                card_color=None,
                muted_color=None,
                border_color=None,
                destructive_color=None,
                support_email=None,
                default_theme="light",
                default_locale=None,
                admin_only_leak="bad",  # type: ignore[call-arg]
            )


# Used to silence unused-import lint when InvalidThemeError isn't
# directly raised in test bodies.
_ = InvalidThemeError
