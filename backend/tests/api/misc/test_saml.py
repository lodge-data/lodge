"""
Tests for SAML authentication.

Unit tests cover pure helpers in backend/core/auth/saml.py.
Integration tests exercise the API routes via the conftest client fixture.

The ACS endpoint requires a real signed assertion -- not feasible without
an actual IdP. The happy path is covered by mocking ``process_acs`` in
backend.enterprise.auth.saml, which lets us verify cookie-setting and redirect
behaviour without needing a real assertion.
"""

from __future__ import annotations

import datetime
from unittest.mock import MagicMock, patch

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from backend.core.auth.tokens import AuthToken
from backend.enterprise.auth.saml import SAML_ATTR_DISPLAY_NAME_OID, SAML_ATTR_EMAIL_OID

# ---------------------------------------------------------------------------
# Self-signed cert fixture for python3-saml
# ---------------------------------------------------------------------------


def _generate_self_signed_pem() -> tuple[str, str]:
    """Return (cert_pem, key_pem) for a throwaway test IdP identity."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "test-idp")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
        .not_valid_after(
            datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3650)
        )
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    ).decode()
    return cert_pem, key_pem


@pytest.fixture(scope="module")
def test_cert_pem():
    cert_pem, _ = _generate_self_signed_pem()
    return cert_pem


# ---------------------------------------------------------------------------
# Unit tests: _strip_pem_headers
# ---------------------------------------------------------------------------


class TestStripPemHeaders:
    def test_strips_begin_end_lines(self):
        from backend.enterprise.auth.saml import _strip_pem_headers

        pem = "-----BEGIN CERTIFICATE-----\nABCDEF\n-----END CERTIFICATE-----\n"
        assert _strip_pem_headers(pem) == "ABCDEF"

    def test_passthrough_when_no_headers(self):
        from backend.enterprise.auth.saml import _strip_pem_headers

        raw = "ABCDEFGHIJ1234"
        assert _strip_pem_headers(raw) == raw

    def test_multiline_body_joined(self):
        from backend.enterprise.auth.saml import _strip_pem_headers

        pem = "-----BEGIN CERTIFICATE-----\nABCD\nEFGH\n-----END CERTIFICATE-----\n"
        assert _strip_pem_headers(pem) == "ABCDEFGH"

    def test_blank_lines_ignored(self):
        from backend.enterprise.auth.saml import _strip_pem_headers

        pem = "-----BEGIN CERTIFICATE-----\n\nABCD\n\n-----END CERTIFICATE-----\n"
        assert _strip_pem_headers(pem) == "ABCD"


# ---------------------------------------------------------------------------
# Unit tests: build_saml_settings
# ---------------------------------------------------------------------------


class TestBuildSamlSettings:
    def test_sp_entity_id_from_setting(self, test_cert_pem):
        from backend.enterprise.auth.saml import build_saml_settings

        with patch(
            "backend.enterprise.auth.saml.settings",
            saml_sp_entity_id="https://sp.example.com",
            saml_idp_entity_id="https://idp.example.com",
            saml_idp_sso_url="https://idp.example.com/sso",
            saml_idp_certificate=test_cert_pem,
            saml_sp_certificate="",
            saml_sp_private_key="",
            debug=False,
        ):
            result = build_saml_settings(
                acs_url="https://sp.example.com/api/auth/saml/acs",
                metadata_url="https://sp.example.com/api/auth/saml/metadata",
            )

        assert result["sp"]["entityId"] == "https://sp.example.com"
        assert result["idp"]["entityId"] == "https://idp.example.com"
        assert result["strict"] is True

    def test_sp_entity_id_falls_back_to_metadata_url(self, test_cert_pem):
        from backend.enterprise.auth.saml import build_saml_settings

        with patch(
            "backend.enterprise.auth.saml.settings",
            saml_sp_entity_id="",
            saml_idp_entity_id="https://idp.example.com",
            saml_idp_sso_url="https://idp.example.com/sso",
            saml_idp_certificate=test_cert_pem,
            saml_sp_certificate="",
            saml_sp_private_key="",
            debug=False,
        ):
            result = build_saml_settings(
                acs_url="https://sp.example.com/api/auth/saml/acs",
                metadata_url="https://sp.example.com/api/auth/saml/metadata",
            )

        assert result["sp"]["entityId"] == "https://sp.example.com/api/auth/saml/metadata"

    def test_acs_url_in_sp_settings(self, test_cert_pem):
        from backend.enterprise.auth.saml import build_saml_settings

        with patch(
            "backend.enterprise.auth.saml.settings",
            saml_sp_entity_id="https://sp.example.com",
            saml_idp_entity_id="https://idp.example.com",
            saml_idp_sso_url="https://idp.example.com/sso",
            saml_idp_certificate=test_cert_pem,
            saml_sp_certificate="",
            saml_sp_private_key="",
            debug=False,
        ):
            result = build_saml_settings(
                acs_url="https://sp.example.com/api/auth/saml/acs",
                metadata_url="https://sp.example.com/api/auth/saml/metadata",
            )

        assert result["sp"]["assertionConsumerService"]["url"] == (
            "https://sp.example.com/api/auth/saml/acs"
        )

    def test_idp_cert_stripped_of_pem_headers(self, test_cert_pem):
        from backend.enterprise.auth.saml import _strip_pem_headers, build_saml_settings

        with patch(
            "backend.enterprise.auth.saml.settings",
            saml_sp_entity_id="https://sp.example.com",
            saml_idp_entity_id="https://idp.example.com",
            saml_idp_sso_url="https://idp.example.com/sso",
            saml_idp_certificate=test_cert_pem,
            saml_sp_certificate="",
            saml_sp_private_key="",
            debug=False,
        ):
            result = build_saml_settings(
                acs_url="https://sp.example.com/api/auth/saml/acs",
                metadata_url="https://sp.example.com/api/auth/saml/metadata",
            )

        # No PEM headers should appear in the settings dict
        assert "-----BEGIN" not in result["idp"]["x509cert"]
        assert result["idp"]["x509cert"] == _strip_pem_headers(test_cert_pem)


# ---------------------------------------------------------------------------
# Unit tests: domain allowlist (mock onelogin at the source import level)
# ---------------------------------------------------------------------------

# python3-saml's OneLogin_Saml2_Auth is imported lazily inside each
# helper function.  Patch the real module so the from-import picks it up.
_ONELOGIN_AUTH = "onelogin.saml2.auth.OneLogin_Saml2_Auth"


def _make_mock_auth(email: str, nameid: str = "user-nameid") -> MagicMock:
    auth = MagicMock()
    auth.get_errors.return_value = []
    auth.is_authenticated.return_value = True
    auth.get_nameid.return_value = nameid
    auth.get_attribute.return_value = [email]
    return auth


class TestDomainAllowlist:
    def test_allowed_domain_passes(self):
        from backend.enterprise.auth.saml import process_acs

        mock_session = MagicMock()
        mock_token = MagicMock()

        with (
            patch("backend.enterprise.auth.saml.settings") as mock_settings,
            patch(_ONELOGIN_AUTH) as MockAuth,
            patch("backend.enterprise.auth.saml._find_or_create_user", return_value=mock_token),
            patch("backend.enterprise.auth.saml.build_saml_settings", return_value={}),
        ):
            mock_settings.saml_attr_email = SAML_ATTR_EMAIL_OID
            mock_settings.saml_attr_display_name = SAML_ATTR_DISPLAY_NAME_OID
            mock_settings.saml_allowed_email_domains = ["allowed.com"]
            mock_settings.debug = False

            MockAuth.return_value = _make_mock_auth("alice@allowed.com")

            result = process_acs(
                "https",
                "sp.example.com",
                {},
                "https://sp.example.com/acs",
                "https://sp.example.com/metadata",
                mock_session,
            )

        assert result is mock_token

    def test_blocked_domain_raises(self):
        from backend.enterprise.auth.saml import process_acs

        mock_session = MagicMock()

        with (
            patch("backend.enterprise.auth.saml.settings") as mock_settings,
            patch(_ONELOGIN_AUTH) as MockAuth,
            patch("backend.enterprise.auth.saml.build_saml_settings", return_value={}),
        ):
            mock_settings.saml_attr_email = SAML_ATTR_EMAIL_OID
            mock_settings.saml_attr_display_name = SAML_ATTR_DISPLAY_NAME_OID
            mock_settings.saml_allowed_email_domains = ["allowed.com"]
            mock_settings.debug = False

            MockAuth.return_value = _make_mock_auth("eve@evil.com")

            with pytest.raises(ValueError, match="Email domain 'evil.com' is not permitted"):
                process_acs(
                    "https",
                    "sp.example.com",
                    {},
                    "https://sp.example.com/acs",
                    "https://sp.example.com/metadata",
                    mock_session,
                )

    def test_empty_allowlist_permits_all_domains(self):
        from backend.enterprise.auth.saml import process_acs

        mock_session = MagicMock()
        mock_token = MagicMock()

        with (
            patch("backend.enterprise.auth.saml.settings") as mock_settings,
            patch(_ONELOGIN_AUTH) as MockAuth,
            patch("backend.enterprise.auth.saml._find_or_create_user", return_value=mock_token),
            patch("backend.enterprise.auth.saml.build_saml_settings", return_value={}),
        ):
            mock_settings.saml_attr_email = SAML_ATTR_EMAIL_OID
            mock_settings.saml_attr_display_name = SAML_ATTR_DISPLAY_NAME_OID
            mock_settings.saml_allowed_email_domains = []
            mock_settings.debug = False

            MockAuth.return_value = _make_mock_auth("bob@any-domain.io")

            result = process_acs(
                "https",
                "sp.example.com",
                {},
                "https://sp.example.com/acs",
                "https://sp.example.com/metadata",
                mock_session,
            )

        assert result is mock_token

    def test_assertion_errors_raise_generic_message(self):
        from backend.enterprise.auth.saml import process_acs

        mock_session = MagicMock()

        with (
            patch("backend.enterprise.auth.saml.settings") as mock_settings,
            patch(_ONELOGIN_AUTH) as MockAuth,
            patch("backend.enterprise.auth.saml.build_saml_settings", return_value={}),
        ):
            mock_settings.saml_attr_email = SAML_ATTR_EMAIL_OID
            mock_settings.saml_allowed_email_domains = []
            mock_settings.debug = False

            bad_auth = MagicMock()
            bad_auth.get_errors.return_value = ["invalid_signature"]
            bad_auth.get_last_error_reason.return_value = "Signature mismatch"
            MockAuth.return_value = bad_auth

            with pytest.raises(ValueError) as exc_info:
                process_acs(
                    "https",
                    "sp.example.com",
                    {},
                    "https://sp.example.com/acs",
                    "https://sp.example.com/metadata",
                    mock_session,
                )

        # Detailed IdP error reason must NOT be surfaced to callers.
        assert "Signature mismatch" not in str(exc_info.value)
        assert "validation failed" in str(exc_info.value)

    def test_missing_email_raises(self):
        from backend.enterprise.auth.saml import process_acs

        mock_session = MagicMock()

        with (
            patch("backend.enterprise.auth.saml.settings") as mock_settings,
            patch(_ONELOGIN_AUTH) as MockAuth,
            patch("backend.enterprise.auth.saml.build_saml_settings", return_value={}),
        ):
            mock_settings.saml_attr_email = SAML_ATTR_EMAIL_OID
            mock_settings.saml_attr_display_name = SAML_ATTR_DISPLAY_NAME_OID
            mock_settings.saml_allowed_email_domains = []
            mock_settings.debug = False

            no_email_auth = MagicMock()
            no_email_auth.get_errors.return_value = []
            no_email_auth.is_authenticated.return_value = True
            no_email_auth.get_nameid.return_value = "opaque-nameid-no-at-sign"
            no_email_auth.get_attribute.return_value = None
            MockAuth.return_value = no_email_auth

            with pytest.raises(ValueError, match="did not contain an email address"):
                process_acs(
                    "https",
                    "sp.example.com",
                    {},
                    "https://sp.example.com/acs",
                    "https://sp.example.com/metadata",
                    mock_session,
                )


# ---------------------------------------------------------------------------
# Integration tests: API routes via conftest client fixture
# ---------------------------------------------------------------------------


class TestSamlConfigEndpoint:
    def test_saml_disabled_returns_false(self, client: TestClient):
        with patch("backend.enterprise.api.saml.settings") as s:
            s.saml_enabled = False
            resp = client.get("/api/auth/saml/config")
        assert resp.status_code == 200
        data = resp.json()
        assert data["saml_enabled"] is False
        assert data["provider_name"] is None

    def test_saml_enabled_returns_true(self, client: TestClient):
        with patch("backend.enterprise.api.saml.settings") as s:
            s.entitlement_sso_enabled = True
            s.saml_enabled = True
            resp = client.get("/api/auth/saml/config")
        assert resp.status_code == 200
        data = resp.json()
        assert data["saml_enabled"] is True
        assert data["provider_name"] == "SSO"

    def test_saml_config_false_when_sso_not_entitled(self, client: TestClient):
        with patch("backend.enterprise.api.saml.settings") as s:
            s.entitlement_sso_enabled = False
            s.saml_enabled = True
            resp = client.get("/api/auth/saml/config")
        assert resp.status_code == 200
        data = resp.json()
        assert data["saml_enabled"] is False
        assert data["provider_name"] is None


class TestBaseUrl:
    """saml_sp_base_url must take precedence over the Host header."""

    def test_configured_base_url_overrides_host_header(self, client: TestClient):
        captured: list[str] = []

        def _capture_login_url(scheme, http_host, acs_url, metadata_url):
            captured.append(acs_url)
            return "https://idp.test/sso"

        with (
            patch("backend.enterprise.api.saml.settings") as s,
            patch("backend.enterprise.auth.saml.get_login_url", side_effect=_capture_login_url),
        ):
            s.saml_enabled = True
            s.saml_sp_base_url = "https://sp.example.com"
            resp = client.get(
                "/api/auth/saml/login",
                follow_redirects=False,
                headers={"host": "evil.attacker.com"},
            )

        assert resp.status_code == 302
        assert captured[0] == "https://sp.example.com/api/auth/saml/acs"


class TestSamlLoginEndpoint:
    def test_disabled_returns_503(self, client: TestClient):
        with patch("backend.enterprise.api.saml.settings") as s:
            s.entitlement_sso_enabled = True
            s.saml_enabled = False
            resp = client.get("/api/auth/saml/login", follow_redirects=False)
        assert resp.status_code == 503

    def test_not_entitled_returns_403(self, client: TestClient):
        with patch("backend.enterprise.api.saml.settings") as s:
            s.entitlement_sso_enabled = False
            s.saml_enabled = True
            resp = client.get("/api/auth/saml/login", follow_redirects=False)
        assert resp.status_code == 403
        assert "SSO add-on" in resp.json()["detail"]

    def test_enabled_redirects_to_idp(self, client: TestClient):
        fake_sso_url = "https://idp.test/sso?SAMLRequest=ENCODED"

        with (
            patch("backend.enterprise.api.saml.settings") as s,
            patch("backend.enterprise.auth.saml.get_login_url", return_value=fake_sso_url),
        ):
            s.entitlement_sso_enabled = True
            s.saml_enabled = True
            resp = client.get("/api/auth/saml/login", follow_redirects=False)

        assert resp.status_code == 302
        assert resp.headers["location"] == fake_sso_url


class TestSamlAcsEndpoint:
    def test_disabled_returns_503(self, client: TestClient):
        with patch("backend.enterprise.api.saml.settings") as s:
            s.saml_enabled = False
            resp = client.post("/api/auth/saml/acs", data={"SAMLResponse": "fake"})
        assert resp.status_code == 503

    def test_invalid_assertion_returns_403(self, client: TestClient):
        with (
            patch("backend.enterprise.api.saml.settings") as s,
            patch(
                "backend.enterprise.auth.saml.process_acs",
                side_effect=ValueError("Signature mismatch"),
            ),
        ):
            s.saml_enabled = True
            resp = client.post("/api/auth/saml/acs", data={"SAMLResponse": "bad"})

        assert resp.status_code == 403
        assert "Signature mismatch" in resp.json()["detail"]

    def test_valid_assertion_sets_cookies_and_redirects(self, client: TestClient):
        from backend.config import settings as real_settings

        fake_token = AuthToken(
            access_token="access.tok.en",
            refresh_token="refresh.tok.en",
            token_type="bearer",
            expires_in=1800,
        )

        with (
            patch("backend.enterprise.api.saml.settings") as s,
            patch("backend.enterprise.auth.saml.process_acs", return_value=fake_token),
            patch("backend.api.auth._set_auth_cookies") as mock_set_cookies,
        ):
            s.saml_enabled = True
            s.frontend_url = "http://localhost:5173"
            s.cors_origins = []
            s.cookie_secure = real_settings.cookie_secure
            s.cookie_samesite = real_settings.cookie_samesite
            s.cookie_domain = real_settings.cookie_domain
            s.access_token_expire_minutes = real_settings.access_token_expire_minutes
            s.refresh_token_expire_days = real_settings.refresh_token_expire_days

            resp = client.post(
                "/api/auth/saml/acs",
                data={"SAMLResponse": "valid"},
                follow_redirects=False,
            )

        assert resp.status_code == 302
        assert resp.headers["location"] == "http://localhost:5173"
        mock_set_cookies.assert_called_once()


class TestSamlMetadataEndpoint:
    def test_disabled_returns_503(self, client: TestClient):
        with patch("backend.enterprise.api.saml.settings") as s:
            s.saml_enabled = False
            resp = client.get("/api/auth/saml/metadata")
        assert resp.status_code == 503

    def test_enabled_returns_xml(self, client: TestClient):
        fake_xml = b"<?xml version='1.0'?><EntityDescriptor/>"

        with (
            patch("backend.enterprise.api.saml.settings") as s,
            patch("backend.enterprise.auth.saml.get_sp_metadata", return_value=(fake_xml, [])),
        ):
            s.saml_enabled = True
            resp = client.get("/api/auth/saml/metadata")

        assert resp.status_code == 200
        assert "xml" in resp.headers["content-type"]

    def test_metadata_errors_return_500(self, client: TestClient):
        with (
            patch("backend.enterprise.api.saml.settings") as s,
            patch(
                "backend.enterprise.auth.saml.get_sp_metadata",
                return_value=(b"", ["ACS URL missing"]),
            ),
        ):
            s.saml_enabled = True
            resp = client.get("/api/auth/saml/metadata")

        assert resp.status_code == 500
        assert "ACS URL missing" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# Regression: deactivated user blocked on account-linking path
# ---------------------------------------------------------------------------


class TestFindOrCreateUserIsActiveCheck:
    """Deactivated users must be rejected even on the first SAML sign-in
    (account-linking path), not just on subsequent logins."""

    def test_deactivated_user_rejected_on_email_link(self):
        from backend.enterprise.auth.saml import _find_or_create_user

        deactivated = MagicMock()
        deactivated.is_active = False
        deactivated.email = "eve@example.com"

        mock_session = MagicMock()
        mock_session.scalars.return_value.first.side_effect = [None, deactivated]

        with pytest.raises(ValueError, match="deactivated"):
            _find_or_create_user(
                mock_session,
                email="eve@example.com",
                display_name="Eve",
                external_id="saml-nameid-eve",
            )
