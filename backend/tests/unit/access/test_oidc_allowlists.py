"""Tests for the OIDC sign-in allowlists (part of the SSO scoping work).

Pure-function tests against ``_check_oidc_allowlists`` — no DB, no IdP.
The audit/raise wiring lives in ``handle_callback`` and is exercised
via the API tests; this file pins the allowlist policy itself.
"""

from __future__ import annotations

import pytest

from backend.config import settings
from backend.enterprise.auth.oidc import (
    OIDCRejectionReason,
    OIDCScopeRejected,
    _check_oidc_allowlists,
    _extract_groups,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def allowlists_off():
    """Reset every allowlist to empty so each test starts from a known
    state regardless of dev .env or earlier test mutations."""
    original_email = settings.oidc_allowed_email_domains
    original_hd = settings.oidc_allowed_google_hd
    original_groups = settings.oidc_allowed_groups
    original_claim = settings.oidc_groups_claim
    settings.oidc_allowed_email_domains = []
    settings.oidc_allowed_google_hd = []
    settings.oidc_allowed_groups = []
    settings.oidc_groups_claim = "groups"
    try:
        yield
    finally:
        settings.oidc_allowed_email_domains = original_email
        settings.oidc_allowed_google_hd = original_hd
        settings.oidc_allowed_groups = original_groups
        settings.oidc_groups_claim = original_claim


class TestEmailDomainAllowlist:
    def test_empty_allowlist_permits_any_domain(self, allowlists_off):
        result = _check_oidc_allowlists({"email": "anyone@anywhere.example"})
        assert result is None

    def test_allowed_domain_passes(self, allowlists_off):
        settings.oidc_allowed_email_domains = ["acme.com", "corp.acme.com"]
        result = _check_oidc_allowlists({"email": "alice@acme.com"})
        assert result is None

    def test_disallowed_domain_rejected_with_structured_reason(self, allowlists_off):
        settings.oidc_allowed_email_domains = ["acme.com"]
        result = _check_oidc_allowlists({"email": "intruder@evil.example"})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED
        assert "evil.example" in str(result)

    def test_domain_match_is_case_insensitive(self, allowlists_off):
        settings.oidc_allowed_email_domains = ["ACME.com"]
        result = _check_oidc_allowlists({"email": "alice@acme.COM"})
        assert result is None

    def test_subdomain_does_not_match_parent(self, allowlists_off):
        # Subdomain isolation matters: "evil.acme.com" is a different
        # email tenant than "acme.com" and the operator must opt in
        # explicitly. Otherwise a contractor on a sub-tenant could
        # impersonate the parent.
        settings.oidc_allowed_email_domains = ["acme.com"]
        result = _check_oidc_allowlists({"email": "alice@evil.acme.com"})
        assert isinstance(result, OIDCScopeRejected)

    def test_email_without_at_sign_rejected(self, allowlists_off):
        settings.oidc_allowed_email_domains = ["acme.com"]
        result = _check_oidc_allowlists({"email": "no-at-sign-here"})
        assert isinstance(result, OIDCScopeRejected)

    def test_blank_entries_in_allowlist_are_ignored(self, allowlists_off):
        # Operators sometimes paste comma-separated lists with stray
        # whitespace; an empty entry should not silently allow blank
        # domains through.
        settings.oidc_allowed_email_domains = ["acme.com", "", "  "]
        result = _check_oidc_allowlists({"email": "alice@"})
        assert isinstance(result, OIDCScopeRejected)


class TestGoogleHostedDomainAllowlist:
    def test_empty_hd_allowlist_permits_any_account(self, allowlists_off):
        result = _check_oidc_allowlists(
            {"email": "alice@gmail.com"}  # no hd claim
        )
        assert result is None

    def test_empty_hd_allowlist_permits_account_with_hd_claim(self, allowlists_off):
        # When the allowlist is unconfigured, the presence of an `hd`
        # claim must not accidentally trigger the rejection branch.
        result = _check_oidc_allowlists({"email": "alice@acme.com", "hd": "acme.com"})
        assert result is None

    def test_matching_hd_claim_passes(self, allowlists_off):
        settings.oidc_allowed_google_hd = ["acme.com"]
        result = _check_oidc_allowlists({"email": "alice@acme.com", "hd": "acme.com"})
        assert result is None

    def test_personal_account_rejected_when_hd_required(self, allowlists_off):
        # Personal Gmail accounts have no hd claim. With Workspace
        # restriction in place, absence-of-claim must fail closed.
        settings.oidc_allowed_google_hd = ["acme.com"]
        result = _check_oidc_allowlists({"email": "alice@gmail.com"})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.GOOGLE_HD_NOT_ALLOWED

    def test_wrong_workspace_rejected(self, allowlists_off):
        settings.oidc_allowed_google_hd = ["acme.com"]
        result = _check_oidc_allowlists({"email": "alice@evil.com", "hd": "evil.com"})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.GOOGLE_HD_NOT_ALLOWED

    def test_hd_match_is_case_insensitive(self, allowlists_off):
        settings.oidc_allowed_google_hd = ["Acme.COM"]
        result = _check_oidc_allowlists({"email": "alice@acme.com", "hd": "ACME.com"})
        assert result is None


class TestGroupAllowlist:
    def test_empty_allowlist_permits_user_with_no_groups(self, allowlists_off):
        result = _check_oidc_allowlists({"email": "alice@acme.com"})
        assert result is None

    def test_empty_allowlist_permits_user_with_groups(self, allowlists_off):
        # Presence of a `groups` claim must not trigger a rejection
        # branch when the allowlist is unconfigured.
        result = _check_oidc_allowlists({"email": "alice@acme.com", "groups": ["random"]})
        assert result is None

    def test_user_in_allowed_group_passes(self, allowlists_off):
        settings.oidc_allowed_groups = ["engineering", "admins"]
        result = _check_oidc_allowlists(
            {"email": "alice@acme.com", "groups": ["engineering", "ops"]}
        )
        assert result is None

    def test_user_in_no_allowed_group_rejected(self, allowlists_off):
        settings.oidc_allowed_groups = ["engineering"]
        result = _check_oidc_allowlists(
            {"email": "alice@acme.com", "groups": ["sales", "marketing"]}
        )
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.GROUP_NOT_ALLOWED

    def test_missing_groups_claim_fails_closed(self, allowlists_off):
        # Operator restriction in place + IdP didn't return the claim:
        # treat as "not authorized" rather than "no restriction applies."
        settings.oidc_allowed_groups = ["engineering"]
        result = _check_oidc_allowlists({"email": "alice@acme.com"})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.GROUP_NOT_ALLOWED

    def test_empty_groups_list_fails_closed(self, allowlists_off):
        # An IdP returning `groups: []` (user belongs to no groups) must
        # also be rejected when a group restriction is in place.
        settings.oidc_allowed_groups = ["engineering"]
        result = _check_oidc_allowlists({"email": "alice@acme.com", "groups": []})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.GROUP_NOT_ALLOWED

    def test_group_match_is_case_sensitive(self, allowlists_off):
        # Groups are IdP-assigned identifiers (often UUIDs in Azure AD).
        # Case-folding would create false matches between distinct groups.
        settings.oidc_allowed_groups = ["Engineering"]
        result = _check_oidc_allowlists({"email": "alice@acme.com", "groups": ["engineering"]})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.GROUP_NOT_ALLOWED

    def test_custom_groups_claim_path(self, allowlists_off):
        # Auth0 with custom rules: groups arrive on a namespaced claim.
        settings.oidc_groups_claim = "https://example.com/groups"
        settings.oidc_allowed_groups = ["engineering"]
        result = _check_oidc_allowlists(
            {
                "email": "alice@acme.com",
                "https://example.com/groups": ["engineering"],
            }
        )
        assert result is None

    def test_groups_claim_as_single_string_normalized(self, allowlists_off):
        # Some IdPs send a single-string claim when the user belongs to
        # only one group. Must be treated as a one-element list.
        settings.oidc_allowed_groups = ["engineering"]
        result = _check_oidc_allowlists({"email": "alice@acme.com", "groups": "engineering"})
        assert result is None

    def test_azure_ad_uuid_groups(self, allowlists_off):
        # Azure AD returns group object IDs, not names. The operator
        # configures the same UUIDs in the allowlist.
        settings.oidc_allowed_groups = ["a0000150-0000-2000-3000-000000000150"]
        result = _check_oidc_allowlists(
            {
                "email": "alice@acme.com",
                "groups": ["a0000150-0000-2000-3000-000000000150"],
            }
        )
        assert result is None


class TestExtractGroups:
    def test_missing_claim_is_empty_set(self):
        assert _extract_groups({}) == set()

    def test_string_claim_normalized_to_set(self):
        assert _extract_groups({"groups": "engineering"}) == {"engineering"}

    def test_empty_string_claim_is_empty_set(self):
        assert _extract_groups({"groups": ""}) == set()

    def test_list_claim_normalized_to_set(self):
        result = _extract_groups({"groups": ["engineering", "ops", "engineering"]})
        assert result == {"engineering", "ops"}

    def test_falsy_entries_in_list_dropped(self):
        result = _extract_groups({"groups": ["engineering", "", None]})
        assert result == {"engineering"}

    def test_unexpected_type_is_empty_set(self):
        # Defensive: a malformed IdP claim must not crash the gate.
        assert _extract_groups({"groups": {"nested": "dict"}}) == set()
        assert _extract_groups({"groups": 42}) == set()


class TestCombinedAllowlists:
    def test_email_check_runs_before_hd_check(self, allowlists_off):
        # The email-domain rejection must surface first so an operator
        # debugging a misconfigured IdP sees the most specific reason.
        settings.oidc_allowed_email_domains = ["acme.com"]
        settings.oidc_allowed_google_hd = ["acme.com"]
        result = _check_oidc_allowlists({"email": "alice@evil.com", "hd": "evil.com"})
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED

    def test_hd_check_runs_before_group_check(self, allowlists_off):
        # Order matters for diagnostic clarity: when both fail, the
        # earlier (more specific) reason wins.
        settings.oidc_allowed_google_hd = ["acme.com"]
        settings.oidc_allowed_groups = ["engineering"]
        result = _check_oidc_allowlists(
            {"email": "alice@evil.com", "hd": "evil.com", "groups": ["sales"]}
        )
        assert isinstance(result, OIDCScopeRejected)
        assert result.reason is OIDCRejectionReason.GOOGLE_HD_NOT_ALLOWED

    def test_all_allowlists_satisfied(self, allowlists_off):
        settings.oidc_allowed_email_domains = ["acme.com"]
        settings.oidc_allowed_google_hd = ["acme.com"]
        settings.oidc_allowed_groups = ["engineering"]
        result = _check_oidc_allowlists(
            {
                "email": "alice@acme.com",
                "hd": "acme.com",
                "groups": ["engineering"],
            }
        )
        assert result is None
