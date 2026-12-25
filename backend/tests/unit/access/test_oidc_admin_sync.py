"""Tests for OIDC group → admin role sync (part of the SSO scoping work).

Covers the pure ``_compute_admin_from_groups`` policy function in
isolation. The session-mutating ``OIDCAuthProvider._sync_admin_role``
path is exercised end-to-end via the API tests; this file pins the
policy itself."""

from __future__ import annotations

import pytest

from backend.config import settings
from backend.enterprise.auth.oidc import _compute_admin_from_groups

pytestmark = pytest.mark.unit


@pytest.fixture
def admin_groups_off():
    """Reset admin-group sync to disabled so each test starts from a
    known state regardless of dev .env or earlier test mutations."""
    original_admin = settings.oidc_admin_groups
    original_claim = settings.oidc_groups_claim
    settings.oidc_admin_groups = []
    settings.oidc_groups_claim = "groups"
    try:
        yield
    finally:
        settings.oidc_admin_groups = original_admin
        settings.oidc_groups_claim = original_claim


class TestComputeAdminFromGroups:
    def test_disabled_returns_none(self, admin_groups_off):
        # Empty config = legacy behavior: don't touch is_admin.
        result = _compute_admin_from_groups({"groups": ["admins"]})
        assert result is None

    def test_user_in_admin_group_grants_admin(self, admin_groups_off):
        settings.oidc_admin_groups = ["lodge-admins"]
        result = _compute_admin_from_groups({"groups": ["lodge-admins"]})
        assert result is True

    def test_user_in_one_of_many_admin_groups_grants_admin(self, admin_groups_off):
        settings.oidc_admin_groups = ["lodge-admins", "platform-engineers"]
        result = _compute_admin_from_groups({"groups": ["platform-engineers", "ops"]})
        assert result is True

    def test_user_not_in_admin_group_revokes_admin(self, admin_groups_off):
        settings.oidc_admin_groups = ["lodge-admins"]
        result = _compute_admin_from_groups({"groups": ["engineering", "ops"]})
        assert result is False

    def test_user_with_no_groups_revokes_admin(self, admin_groups_off):
        # Active sync + missing groups claim must revoke, not preserve.
        settings.oidc_admin_groups = ["lodge-admins"]
        result = _compute_admin_from_groups({"email": "alice@acme.com"})
        assert result is False

    def test_match_is_case_sensitive(self, admin_groups_off):
        # Group identifiers (especially Azure AD UUIDs) must not be
        # case-folded — would create false matches between distinct IDs.
        settings.oidc_admin_groups = ["Admins"]
        result = _compute_admin_from_groups({"groups": ["admins"]})
        assert result is False

    def test_custom_claim_path_respected(self, admin_groups_off):
        settings.oidc_admin_groups = ["lodge-admins"]
        settings.oidc_groups_claim = "https://example.com/groups"
        result = _compute_admin_from_groups(
            {
                "https://example.com/groups": ["lodge-admins"],
                "groups": ["irrelevant"],  # default claim is ignored
            }
        )
        assert result is True

    def test_blank_admin_group_entries_ignored(self, admin_groups_off):
        # Operators sometimes paste comma-separated lists with stray
        # whitespace; an empty entry should not silently match anything.
        settings.oidc_admin_groups = ["lodge-admins", "", "  "]
        result = _compute_admin_from_groups({"groups": [""]})
        assert result is False
