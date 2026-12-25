"""Unit tests for the OIDC sign-in gate's per-tenant domain logic.

The gate honors the per-tenant ``allowed_email_domains`` only when a
``tenant_config`` is supplied. When ``require_verified_domain`` is
true on that config, only entries that appear in
``tenant_verified_domains`` are honored — everything else gets
EMAIL_DOMAIN_NOT_ALLOWED. When false, every entry is honored
regardless of verification status (preserves prior behavior for
tenants that haven't opted into the domain-verification hardening).
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.enterprise.auth.oidc import OIDCRejectionReason, _check_oidc_allowlists


@dataclass
class _FakeConfig:
    allowed_email_domains: str
    require_verified_domain: bool = False


class TestPerTenantGate:
    def test_no_config_falls_back_to_global_allow(self) -> None:
        # No tenant config -> the gate uses the global setting, which
        # in test config has no email-domain allowlist set.
        rejection = _check_oidc_allowlists(
            {"email": "anyone@elsewhere.test"},
            tenant_config=None,
            tenant_verified_domains=None,
        )
        # The global setting may be empty in test config; assert the
        # per-tenant path didn't reject. (Other globals like MFA may
        # still apply but won't on this minimal userinfo.)
        assert rejection is None or rejection.reason != OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED

    def test_per_tenant_allow_without_verification_flag_honors_all(self) -> None:
        cfg = _FakeConfig(
            allowed_email_domains="acme.test, partner.example",
            require_verified_domain=False,
        )
        rejection = _check_oidc_allowlists(
            {"email": "alice@acme.test"},
            tenant_config=cfg,
            tenant_verified_domains=set(),
        )
        assert rejection is None

    def test_per_tenant_allow_rejects_unlisted_domain(self) -> None:
        cfg = _FakeConfig(
            allowed_email_domains="acme.test",
            require_verified_domain=False,
        )
        rejection = _check_oidc_allowlists(
            {"email": "alice@evil.test"},
            tenant_config=cfg,
            tenant_verified_domains=set(),
        )
        assert rejection is not None
        assert rejection.reason == OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED

    def test_require_verified_domain_rejects_unverified_listed_domain(self) -> None:
        cfg = _FakeConfig(
            allowed_email_domains="acme.test, partner.example",
            require_verified_domain=True,
        )
        # acme.test is listed but not in the verified set.
        rejection = _check_oidc_allowlists(
            {"email": "alice@acme.test"},
            tenant_config=cfg,
            tenant_verified_domains={"partner.example"},
        )
        assert rejection is not None
        assert rejection.reason == OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED

    def test_require_verified_domain_allows_verified_listed_domain(self) -> None:
        cfg = _FakeConfig(
            allowed_email_domains="acme.test, partner.example",
            require_verified_domain=True,
        )
        rejection = _check_oidc_allowlists(
            {"email": "alice@partner.example"},
            tenant_config=cfg,
            tenant_verified_domains={"partner.example"},
        )
        assert rejection is None

    def test_require_verified_domain_with_no_verified_set_blocks_everyone(self) -> None:
        cfg = _FakeConfig(
            allowed_email_domains="acme.test",
            require_verified_domain=True,
        )
        # Defensive: even the listed domain is rejected when
        # tenant_verified_domains is empty (operator opted into the
        # gate but hasn't proven any domain yet).
        rejection = _check_oidc_allowlists(
            {"email": "alice@acme.test"},
            tenant_config=cfg,
            tenant_verified_domains=None,
        )
        assert rejection is not None
        assert rejection.reason == OIDCRejectionReason.EMAIL_DOMAIN_NOT_ALLOWED

    def test_per_tenant_path_is_case_insensitive(self) -> None:
        cfg = _FakeConfig(
            allowed_email_domains="ACME.test",
            require_verified_domain=False,
        )
        rejection = _check_oidc_allowlists(
            {"email": "Alice@Acme.Test"},
            tenant_config=cfg,
            tenant_verified_domains=set(),
        )
        # Both sides normalize to lowercase; should pass.
        assert rejection is None

    def test_empty_allowed_email_domains_means_no_per_tenant_gate(self) -> None:
        cfg = _FakeConfig(
            allowed_email_domains="",
            require_verified_domain=True,
        )
        # An empty per-tenant list means "don't apply a per-tenant
        # filter" — fall back to the global setting (which is empty
        # in test config, so allow).
        rejection = _check_oidc_allowlists(
            {"email": "alice@anywhere.test"},
            tenant_config=cfg,
            tenant_verified_domains=set(),
        )
        assert rejection is None
