"""Integration tests for per-user locale preferences."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.user.locale import router as user_locale_router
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
from backend.modules.tenants.locales import (
    FALLBACK_LOCALE,
    SUPPORTED_LOCALES,
    InvalidLocaleError,
    LocaleAccessDeniedError,
    LocalePreference,
    canonicalize_locale,
    get_user_locale,
    set_user_locale,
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
    app.include_router(user_locale_router, prefix="/api")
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
) -> Tenant:
    tenant = Tenant(
        id=uuid.uuid4(),
        name=name,
        slug=slug,
        display_name=None,
        status="active",
        settings_json={},
        deleted_at=None,
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant


# ---------------------------------------------------------------------------
# canonicalize_locale (pure function)
# ---------------------------------------------------------------------------


class TestCanonicalize:
    def test_lang_only(self) -> None:
        assert canonicalize_locale("en") == "en"
        assert canonicalize_locale("EN") == "en"
        assert canonicalize_locale("  en  ") == "en"

    def test_lang_region(self) -> None:
        assert canonicalize_locale("en-us") == "en-US"
        assert canonicalize_locale("EN-US") == "en-US"
        assert canonicalize_locale("pt-br") == "pt-BR"

    def test_underscore_replaced(self) -> None:
        # POSIX-style "en_US" → "en-US".
        assert canonicalize_locale("en_US") == "en-US"

    def test_lang_script_region(self) -> None:
        assert canonicalize_locale("zh-hans-cn") == "zh-Hans-CN"
        assert canonicalize_locale("sr-latn-rs") == "sr-Latn-RS"

    def test_three_letter_lang(self) -> None:
        assert canonicalize_locale("haw") == "haw"

    def test_empty_rejected(self) -> None:
        for bad in ("", "   "):
            with pytest.raises(InvalidLocaleError):
                canonicalize_locale(bad)

    def test_non_string_rejected(self) -> None:
        with pytest.raises(InvalidLocaleError):
            canonicalize_locale(0)  # type: ignore[arg-type]

    def test_malformed_rejected(self) -> None:
        for bad in (
            "1en",  # leading digit
            "english",  # > 3 letters in lang subtag
            "en-USA",  # alpha-3 region — BCP-47 region subtag is alpha-2
            # OR digit-3 (UN M.49); alpha-3 is not a valid region.
            "en-",  # empty trailing
            "-en",  # empty leading
            "en@US",  # invalid separator survives because @ isn't replaced
        ):
            with pytest.raises(InvalidLocaleError):
                canonicalize_locale(bad)


# ---------------------------------------------------------------------------
# LocalePreference validator
# ---------------------------------------------------------------------------


class TestLocalePreferenceValidator:
    def test_none_round_trip(self) -> None:
        assert LocalePreference().locale_preference is None

    def test_supported_value_accepted(self) -> None:
        # Current supported set: en / es / pt-BR / fr / ru / zh-CN / zh-TW.
        for v in ("en", "es", "pt-BR", "fr", "ru", "zh-CN", "zh-TW"):
            assert LocalePreference(locale_preference=v).locale_preference == v

    def test_canonicalized_input_lowercases_lang(self) -> None:
        # Even a value that's not in SUPPORTED_LOCALES gets
        # canonicalized first, then rejected. The canonicalization
        # itself must not raise.
        with pytest.raises(Exception):
            LocalePreference(locale_preference="EN-US")
        # But "en-US" if added to the supported set would round-
        # trip; for now only bare "en" is supported.

    def test_unsupported_locale_rejected(self) -> None:
        # es / pt-BR / fr / ru / zh-CN / zh-TW are supported;
        # only locales OUTSIDE the current set must still reject.
        for bad in ("de", "ja", "klingon", "zh-HK"):
            with pytest.raises(Exception):
                LocalePreference(locale_preference=bad)

    def test_non_string_rejected(self) -> None:
        for bad in (0, 1, True, [], {}):
            with pytest.raises(Exception):
                LocalePreference(locale_preference=bad)  # type: ignore[arg-type]

    def test_supported_set_pinned(self) -> None:
        # Regression: a future maintainer adding a locale must
        # update both the set + the catalog metadata + this
        # test. The set currently includes es / pt-BR / fr / ru / zh-CN / zh-TW.
        assert SUPPORTED_LOCALES == frozenset(
            {"en", "es", "pt-BR", "fr", "ru", "zh-CN", "zh-TW"}
        )

    def test_fallback_in_supported_set(self) -> None:
        # Invariant: FALLBACK_LOCALE must always be a member of
        # SUPPORTED_LOCALES — otherwise the resolution chain has
        # no terminal value.
        assert FALLBACK_LOCALE in SUPPORTED_LOCALES


# ---------------------------------------------------------------------------
# BrandingSettings.default_locale validator
# ---------------------------------------------------------------------------


class TestBrandingDefaultLocale:
    def test_none_default(self) -> None:
        assert BrandingSettings().default_locale is None

    def test_supported_accepted(self) -> None:
        assert BrandingSettings(default_locale="en").default_locale == "en"

    def test_unsupported_rejected(self) -> None:
        with pytest.raises(Exception):
            BrandingSettings(default_locale="klingon")

    def test_malformed_rejected(self) -> None:
        with pytest.raises(Exception):
            BrandingSettings(default_locale="1en")

    def test_non_string_rejected(self) -> None:
        # Mode="before" + isinstance guard mirrors the theme validator.
        for bad in (0, True, []):
            with pytest.raises(Exception):
                BrandingSettings(default_locale=bad)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestService:
    def test_get_unset_returns_none(self, db_session: Session, admin_user: User) -> None:
        assert get_user_locale(db_session, user_id=admin_user.id).locale_preference is None

    def test_set_then_get_round_trip(self, db_session: Session, admin_user: User) -> None:
        set_user_locale(
            db_session,
            user_id=admin_user.id,
            pref=LocalePreference(locale_preference="en"),
        )
        db_session.commit()
        assert get_user_locale(db_session, user_id=admin_user.id).locale_preference == "en"

    def test_clear_resets_to_none(self, db_session: Session, admin_user: User) -> None:
        set_user_locale(
            db_session,
            user_id=admin_user.id,
            pref=LocalePreference(locale_preference="en"),
        )
        set_user_locale(db_session, user_id=admin_user.id, pref=LocalePreference())
        db_session.commit()
        assert get_user_locale(db_session, user_id=admin_user.id).locale_preference is None

    def test_get_recovers_from_unsupported_db_value(
        self, db_session: Session, admin_user: User
    ) -> None:
        # Locale was once supported, then removed. Hand-edited
        # row carries a stale value. Service treats it as None.
        admin_user.locale_preference = "klingon"
        db_session.add(admin_user)
        db_session.commit()
        assert get_user_locale(db_session, user_id=admin_user.id).locale_preference is None

    def test_set_unknown_user_raises(self, db_session: Session) -> None:
        with pytest.raises(LookupError):
            set_user_locale(
                db_session,
                user_id=uuid.uuid4(),
                pref=LocalePreference(locale_preference="en"),
            )

    def test_set_inactive_user_raises_access_denied(
        self, db_session: Session, admin_user: User
    ) -> None:
        admin_user.is_active = False
        db_session.add(admin_user)
        db_session.commit()
        with pytest.raises(LocaleAccessDeniedError):
            set_user_locale(
                db_session,
                user_id=admin_user.id,
                pref=LocalePreference(locale_preference="en"),
            )


# ---------------------------------------------------------------------------
# User-prefs endpoints
# ---------------------------------------------------------------------------


class TestUserLocaleEndpoints:
    def test_get_unset_200(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/users/me/locale")
        assert res.status_code == 200
        assert res.json() == {"locale_preference": None}

    def test_patch_then_get_round_trip(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.patch("/api/users/me/locale", json={"locale_preference": "en"})
        assert res.status_code == 200
        assert res.json() == {"locale_preference": "en"}
        res2 = client.get("/api/users/me/locale")
        assert res2.json() == {"locale_preference": "en"}

    def test_patch_clear_persists_null(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        client.patch("/api/users/me/locale", json={"locale_preference": "en"})
        res = client.patch("/api/users/me/locale", json={"locale_preference": None})
        assert res.status_code == 200
        assert res.json() == {"locale_preference": None}

    def test_patch_unsupported_locale_422(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.patch("/api/users/me/locale", json={"locale_preference": "klingon"})
        assert res.status_code == 422

    def test_cross_user_isolation(
        self, db_session: Session, admin_user: User, normal_user: User
    ) -> None:
        _bind_session(db_session)
        client_a = TestClient(_make_app(admin_user))
        client_a.patch("/api/users/me/locale", json={"locale_preference": "en"})
        client_b = TestClient(_make_app(normal_user))
        res = client_b.get("/api/users/me/locale")
        assert res.json() == {"locale_preference": None}

    def test_service_account_principal_403(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        app = FastAPI()
        app.include_router(user_locale_router, prefix="/api")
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
        res = client.get("/api/users/me/locale")
        assert res.status_code == 403

    def test_inactive_user_patch_returns_403(self, db_session: Session, admin_user: User) -> None:
        admin_user.is_active = False
        db_session.add(admin_user)
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.patch("/api/users/me/locale", json={"locale_preference": "en"})
        assert res.status_code == 403


# ---------------------------------------------------------------------------
# Public branding surfaces default_locale
# ---------------------------------------------------------------------------


class TestPublicBrandingDefaultLocale:
    def test_default_locale_surfaces_via_public_endpoint(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant = _seed_tenant(db_session, slug="acme")
        token = _current_tenant_id.set(tenant.id)
        try:
            set_branding(
                db_session,
                tenant_id=tenant.id,
                branding=BrandingSettings(default_locale="en"),
            )
            db_session.commit()
        finally:
            _current_tenant_id.reset(token)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "acme"})
        assert res.status_code == 200
        assert res.json()["default_locale"] == "en"

    def test_default_locale_absent_when_unset(self, db_session: Session, admin_user: User) -> None:
        _seed_tenant(db_session, slug="acme")
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        res = client.get("/api/branding", params={"slug": "acme"})
        assert res.status_code == 200
        assert res.json()["default_locale"] is None

    def test_public_branding_read_field_set_pinned(self) -> None:
        # Regression: PublicBrandingRead is extras-forbid + the
        # fields below are the locked public set. An admin-only field
        # can't sneak through without an explicit edit.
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
            default_theme=None,
            default_locale="en",
        )
        assert ok.default_locale == "en"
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
                default_theme=None,
                default_locale="en",
                admin_only_leak="bad",  # type: ignore[call-arg]
            )


# Used to silence unused-import lint when types aren't directly raised
# in test bodies.
_ = (datetime, timezone)
