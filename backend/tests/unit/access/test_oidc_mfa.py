"""Tests for the OIDC MFA gate (part of the SSO scoping work).

Pure-function tests against ``_check_oidc_allowlists`` and
``_extract_amr`` -- no DB, no IdP."""

from __future__ import annotations

import pytest

from backend.config import settings
from backend.enterprise.auth.oidc import (
    OIDCRejectionReason,
    OIDCScopeRejected,
    _check_oidc_allowlists,
    _extract_amr,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def mfa_off():
    original_require = settings.oidc_require_mfa
    original_amr = settings.oidc_required_amr_values
    settings.oidc_require_mfa = False
    settings.oidc_required_amr_values = ["mfa", "otp", "hwk"]
    try:
        yield
    finally:
        settings.oidc_require_mfa = original_require
        settings.oidc_required_amr_values = original_amr


class TestExtractAmr:
    def test_missing_claim_is_empty_set(self):
        assert _extract_amr({}) == set()

    def test_string_claim_normalized(self):
        assert _extract_amr({"amr": "mfa"}) == {"mfa"}

    def test_empty_string_claim_is_empty_set(self):
        assert _extract_amr({"amr": ""}) == set()

    def test_list_claim_normalized(self):
        assert _extract_amr({"amr": ["pwd", "mfa"]}) == {"pwd", "mfa"}

    def test_falsy_entries_dropped(self):
        assert _extract_amr({"amr": ["mfa", "", None]}) == {"mfa"}

    def test_unexpected_type_is_empty_set(self):
        # Defensive: malformed claim must not crash the gate.
        assert _extract_amr({"amr": {"nested": "dict"}}) == set()
        assert _extract_amr({"amr": 42}) == set()


class TestMfaGate:
    def test_disabled_permits_no_amr(self, mfa_off):
        result = _check_oidc_allowlists({"email": "alice@acme.com"})
        assert result is None

    def test_disabled_permits_pwd_only(self, mfa_off):
        result = _check_oidc_allowlists({"email": "alice@acme.com", "amr": ["pwd"]})
        assert result is None

    def test_required_with_acceptable_amr_passes(self, mfa_off):
        settings.oidc_require_mfa = True
        result = _check_oidc_allowlists({"email": "alice@acme.com", "amr": ["pwd", "mfa"]})
        assert result is None

    def test_required_with_only_pwd_rejected(self, mfa_off):
        settings.oidc_require_mfa = True
        result = _check_oidc_allowlists({"email": "alice@acme.com", "amr": ["pwd"]})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.MFA_REQUIRED

    def test_required_with_missing_claim_fails_closed(self, mfa_off):
        settings.oidc_require_mfa = True
        result = _check_oidc_allowlists({"email": "alice@acme.com"})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.MFA_REQUIRED

    def test_required_with_empty_amr_fails_closed(self, mfa_off):
        settings.oidc_require_mfa = True
        result = _check_oidc_allowlists({"email": "alice@acme.com", "amr": []})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.MFA_REQUIRED

    def test_required_with_string_claim(self, mfa_off):
        # Some IdPs send a single string for one method; normalize it.
        settings.oidc_require_mfa = True
        result = _check_oidc_allowlists({"email": "alice@acme.com", "amr": "mfa"})
        assert result is None

    def test_strict_hwk_only(self, mfa_off):
        settings.oidc_require_mfa = True
        settings.oidc_required_amr_values = ["hwk"]
        passes = _check_oidc_allowlists({"email": "alice@acme.com", "amr": ["hwk"]})
        rejects = _check_oidc_allowlists({"email": "alice@acme.com", "amr": ["mfa", "otp"]})
        assert passes is None
        assert isinstance(rejects, OIDCScopeRejected)
