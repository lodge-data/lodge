"""Integration tests for the public i18n locale catalog."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.platform.i18n import router as i18n_router
from backend.modules.tenants.locales import (
    FALLBACK_LOCALE,
    SUPPORTED_LOCALES,
    LocaleMetadata,
    LocalePreference,
    canonicalize_locale,
    list_locale_catalog,
)

pytestmark = pytest.mark.integration


def _make_app() -> FastAPI:
    app = FastAPI()
    app.include_router(i18n_router, prefix="/api")
    return app


# ---------------------------------------------------------------------------
# Supported set
# ---------------------------------------------------------------------------


class TestSupportedSet:
    def test_supported_set_pinned(self) -> None:
        # The supported locale set is expanded from an earlier
        # baseline. Future locale additions MUST update both the
        # set and this test so the API surface change is explicit
        # in the diff.
        assert SUPPORTED_LOCALES == frozenset(
            {"en", "es", "pt-BR", "fr", "ru", "zh-CN", "zh-TW"}
        )

    def test_fallback_still_in_supported_set(self) -> None:
        # Invariant for the fallback locale — a removed fallback
        # would break the resolution chain (user → tenant → fallback).
        assert FALLBACK_LOCALE in SUPPORTED_LOCALES

    def test_new_locales_validate_via_LocalePreference(self) -> None:
        # Each new locale must round-trip through the user-pref
        # validator. The allowlist gate now permits them.
        for loc in ("es", "pt-BR", "fr", "ru", "zh-CN", "zh-TW"):
            assert LocalePreference(locale_preference=loc).locale_preference == loc

    def test_new_locales_canonicalize(self) -> None:
        # BCP-47 canonicalization for the new entries — region
        # uppercase is the round-trip format that matches the
        # SUPPORTED_LOCALES key.
        assert canonicalize_locale("pt-br") == "pt-BR"
        assert canonicalize_locale("PT-BR") == "pt-BR"
        assert canonicalize_locale("ES") == "es"
        assert canonicalize_locale("FR") == "fr"
        assert canonicalize_locale("RU") == "ru"
        assert canonicalize_locale("ZH-cn") == "zh-CN"
        assert canonicalize_locale("zh-tw") == "zh-TW"


# ---------------------------------------------------------------------------
# list_locale_catalog (pure function)
# ---------------------------------------------------------------------------


class TestListLocaleCatalog:
    def test_returns_metadata_for_every_supported_locale(self) -> None:
        catalog = list_locale_catalog()
        codes = {m.code for m in catalog}
        assert codes == SUPPORTED_LOCALES

    def test_sorted_by_english_name(self) -> None:
        catalog = list_locale_catalog()
        english_names = [m.english_name for m in catalog]
        assert english_names == sorted(english_names)

    def test_metadata_has_native_and_english_names(self) -> None:
        # Spot-check a few entries to lock the display strings —
        # these are user-facing and a typo would show up in the
        # locale picker.
        by_code = {m.code: m for m in list_locale_catalog()}
        assert by_code["en"].native_name == "English"
        assert by_code["es"].native_name == "Español"
        assert by_code["pt-BR"].native_name == "Português (Brasil)"
        assert by_code["fr"].native_name == "Français"
        assert by_code["ru"].native_name == "Русский"
        assert by_code["zh-CN"].native_name == "简体中文"
        assert by_code["zh-TW"].native_name == "繁體中文"

    def test_no_locale_marked_rtl_in_25_5(self) -> None:
        # The current set ships en/es/pt/fr/ru/zh — all LTR. The rtl=True
        # field is plumbing for a future Arabic / Hebrew entry.
        for m in list_locale_catalog():
            assert m.rtl is False

    def test_metadata_keys_subset_of_supported(self) -> None:
        # Regression: a future maintainer adding metadata for a
        # locale NOT in SUPPORTED_LOCALES would create a ghost
        # entry that the user-pref validator rejects but the
        # picker advertises. Pin the invariant.
        for m in list_locale_catalog():
            assert m.code in SUPPORTED_LOCALES


# ---------------------------------------------------------------------------
# Public endpoint
# ---------------------------------------------------------------------------


class TestPublicCatalogEndpoint:
    def test_get_returns_200_unauth(self) -> None:
        # No bearer token, no cookie — endpoint is intentionally
        # public so the login page can render the picker.
        client = TestClient(_make_app())
        res = client.get("/api/i18n/locales")
        assert res.status_code == 200

    def test_response_shape(self) -> None:
        client = TestClient(_make_app())
        body = client.get("/api/i18n/locales").json()
        assert isinstance(body, list)
        assert len(body) == len(SUPPORTED_LOCALES)
        for entry in body:
            assert set(entry.keys()) == {"code", "native_name", "english_name", "rtl"}

    def test_response_sorted_by_english_name(self) -> None:
        client = TestClient(_make_app())
        body = client.get("/api/i18n/locales").json()
        names = [e["english_name"] for e in body]
        assert names == sorted(names)

    def test_response_codes_match_supported_set(self) -> None:
        client = TestClient(_make_app())
        body = client.get("/api/i18n/locales").json()
        codes = {e["code"] for e in body}
        assert codes == SUPPORTED_LOCALES

    def test_response_carries_pt_br_capitalization(self) -> None:
        # Region subtag MUST be uppercase in the wire format
        # (BCP-47 canonical) so the frontend's allowlist match
        # against SUPPORTED_LOCALES doesn't miss on case.
        client = TestClient(_make_app())
        body = client.get("/api/i18n/locales").json()
        codes = {e["code"] for e in body}
        assert "pt-BR" in codes
        assert "pt-br" not in codes


# Used to silence unused-import lint
_ = LocaleMetadata
