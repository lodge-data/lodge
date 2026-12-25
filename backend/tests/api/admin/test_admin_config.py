"""Tests for /api/admin/config."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

pytestmark = pytest.mark.integration


class TestEntitlements:
    def test_enterprise_plan_reports_all_surfaces(self, admin_client: TestClient):
        response = admin_client.get("/api/admin/entitlements")
        assert response.status_code == 200
        body = response.json()
        assert body["deployment_plan"] == "enterprise"
        assert body["audit_destinations"] is True
        assert body["lodge_ai_scoring"] is True
        assert body["enterprise_admin"] is True

    def test_business_plan_reports_gated_surfaces(self, admin_client: TestClient, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "deployment_plan", "business")
        monkeypatch.setattr(settings, "entitlement_sso_enabled", True)
        response = admin_client.get("/api/admin/entitlements")
        assert response.status_code == 200
        body = response.json()
        assert body["deployment_plan"] == "business"
        # Business overrides the raw entitlement flags at read time.
        assert body["sso"] is False
        assert body["scim"] is False
        assert body["audit_destinations"] is False
        assert body["lodge_ai_scoring"] is False
        assert body["enterprise_admin"] is False

    def test_requires_authentication(self, client: TestClient):
        response = client.get("/api/admin/entitlements")
        assert response.status_code == 401


class TestPatchConfig:
    def test_allowlisted_key_accepted(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "chunk_size_tokens", "value": 777},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["applied"] is True
        assert body["value"] == 777

    def test_non_allowlisted_key_rejected(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "database_url", "value": "sqlite:///evil"},
        )
        assert response.status_code == 400

    def test_oidc_require_invitation_editable(self, admin_client: TestClient):
        """Auth bools are now in MUTABLE_KEYS so the new
        Authentication admin page can toggle them through the UI."""
        for key in (
            "oidc_require_invitation",
            "oidc_require_mfa",
            "oidc_auto_create_users",
        ):
            res = admin_client.patch("/api/admin/config", json={"key": key, "value": True})
            assert res.status_code == 200, f"{key}: {res.text}"
            assert res.json()["value"] is True

    def test_auth_idle_timeout_minutes_editable(self, admin_client: TestClient):
        res = admin_client.patch(
            "/api/admin/config",
            json={"key": "auth_idle_timeout_minutes", "value": 15},
        )
        assert res.status_code == 200, res.text
        assert res.json()["value"] == 15

    def test_scim_token_editable_and_secret(self, admin_client: TestClient):
        res = admin_client.patch(
            "/api/admin/config",
            json={"key": "scim_auth_token", "value": "scim-secret-value"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["applied"] is True
        assert "scim-secret-value" not in body["value"]
        assert body["value"].startswith("***")

    def test_oidc_allowlists_editable_via_ui(self, admin_client: TestClient):
        for key in (
            "oidc_allowed_email_domains",
            "oidc_allowed_google_hd",
            "oidc_allowed_groups",
            "oidc_admin_groups",
            "oidc_required_amr_values",
        ):
            res = admin_client.patch("/api/admin/config", json={"key": key, "value": ["evil.com"]})
            assert res.status_code == 200, f"{key}: {res.text}"
            assert res.json()["value"] == ["evil.com"]

    def test_oidc_and_saml_provider_settings_editable(self, admin_client: TestClient):
        for key, value in (
            ("oidc_enabled", True),
            ("oidc_provider_url", "https://idp.example.com"),
            ("oidc_client_id", "oidc-client"),
            ("oidc_redirect_uri", "https://app.example.com/api/auth/oidc/callback"),
            ("oidc_scopes", "openid email profile"),
            ("oidc_groups_claim", "groups"),
            ("saml_enabled", True),
            ("saml_sp_entity_id", "https://app.example.com/saml/metadata"),
            ("saml_sp_base_url", "https://app.example.com"),
            ("saml_idp_entity_id", "https://idp.example.com/saml"),
            ("saml_idp_sso_url", "https://idp.example.com/sso"),
            ("saml_idp_certificate", "CERT"),
            ("saml_sp_certificate", "SPCERT"),
            ("saml_auto_create_users", True),
            ("saml_allowed_email_domains", ["example.com"]),
            ("saml_attr_email", "mail"),
            ("saml_attr_display_name", "displayName"),
        ):
            res = admin_client.patch("/api/admin/config", json={"key": key, "value": value})
            assert res.status_code == 200, f"{key}: {res.text}"
            assert res.json()["value"] == value

    def test_auth_provider_secrets_masked(self, admin_client: TestClient):
        for key, value in (
            ("oidc_client_secret", "oidc-client-secret-value"),
            ("saml_sp_private_key", "saml-private-key-value"),
        ):
            res = admin_client.patch("/api/admin/config", json={"key": key, "value": value})
            assert res.status_code == 200, f"{key}: {res.text}"
            assert value not in res.json()["value"]
            assert res.json()["value"].startswith("***")

    def test_oidc_groups_claim_cannot_be_blank(self, admin_client: TestClient):
        res = admin_client.patch(
            "/api/admin/config",
            json={"key": "oidc_groups_claim", "value": "   "},
        )
        assert res.status_code == 400, res.text
        assert "non-empty" in res.json()["detail"]

    def test_exa_api_key_editable_and_secret(
        self,
        admin_client: TestClient,
        monkeypatch,
    ):
        from backend.config import settings

        monkeypatch.setattr(settings, "exa_api_key", "")
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "exa_api_key", "value": "exa-secret-value"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["applied"] is True
        assert "exa-secret-value" not in body["value"]
        assert body["value"].startswith("***")

        config_response = admin_client.get("/api/admin/config")
        assert config_response.status_code == 200
        row = next(r for r in config_response.json()["editable"] if r["key"] == "exa_api_key")
        assert row["secret"] is True
        assert row["is_set"] is True

    def test_get_config_refreshes_persisted_exa_key_when_worker_settings_are_stale(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch,
    ):
        from backend.config import settings
        from backend.core.settings.store import set_setting

        set_setting(db_session, "exa_api_key", "persisted-exa-secret")
        monkeypatch.setattr(settings, "exa_api_key", "")

        response = admin_client.get("/api/admin/config")

        assert response.status_code == 200, response.text
        row = next(r for r in response.json()["editable"] if r["key"] == "exa_api_key")
        assert row["secret"] is True
        assert row["is_set"] is True
        assert row["value"].startswith("***")
        assert settings.exa_api_key == "persisted-exa-secret"

    @pytest.mark.parametrize("provider", ["ddgs", "searxng"])
    def test_web_search_default_provider_is_editable(
        self,
        admin_client: TestClient,
        provider: str,
    ):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "web_search_default_provider", "value": provider},
        )
        assert response.status_code == 200, response.text
        assert response.json()["value"] == provider

    @pytest.mark.parametrize("provider", ["google", "codex"])
    def test_web_search_default_provider_rejects_unknown_value(
        self,
        admin_client: TestClient,
        provider: str,
    ):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "web_search_default_provider", "value": provider},
        )
        assert response.status_code == 400, response.text
        assert "unsupported web search provider" in response.json()["detail"]

    def test_searxng_base_url_rejects_metadata_endpoint(
        self,
        admin_client: TestClient,
    ):
        response = admin_client.patch(
            "/api/admin/config",
            json={
                "key": "searxng_base_url",
                "value": "http://169.254.169.254/latest/meta-data",
            },
        )
        assert response.status_code == 400, response.text
        assert "link-local" in response.json()["detail"]


class TestGetConfig:
    def test_auth_add_on_entitlements_reported(self, admin_client: TestClient, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "entitlement_sso_enabled", True)
        monkeypatch.setattr(settings, "entitlement_scim_enabled", False)
        monkeypatch.setattr(settings, "entitlement_ldap_enabled", False)
        monkeypatch.setattr(settings, "oidc_enabled", True)
        monkeypatch.setattr(settings, "saml_enabled", True)
        monkeypatch.setattr(settings, "scim_auth_token", "configured")

        response = admin_client.get("/api/admin/config")

        assert response.status_code == 200
        auth = response.json()["auth"]
        assert auth["entitlement_sso_enabled"] is True
        assert auth["entitlement_scim_enabled"] is False
        assert auth["entitlement_ldap_enabled"] is False
        assert auth["oidc_effective_enabled"] is True
        assert auth["saml_effective_enabled"] is True
        assert auth["scim_enabled"] is True
        assert auth["scim_effective_enabled"] is False


class TestOpenSearchConfig:
    def test_opensearch_keys_are_editable(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "opensearch_enabled", "value": True},
        )
        assert response.status_code == 200
        assert response.json()["applied"] is True
        assert response.json()["value"] is True

    def test_opensearch_password_is_treated_as_secret(self, admin_client: TestClient, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "opensearch_password", "super-secret-pw-xyz")
        response = admin_client.get("/api/admin/config")
        assert response.status_code == 200
        editable = response.json()["editable"]
        row = next(r for r in editable if r["key"] == "opensearch_password")
        assert row["secret"] is True
        assert row["is_set"] is True
        # Value must be masked, never echoed in full.
        assert "super-secret-pw-xyz" not in row["value"]
        assert row["value"].startswith("***")

    def test_patch_response_masks_secret_values(self, admin_client: TestClient):
        # PATCH must not echo the raw secret back in the response body —
        # it'd land in access logs and browser devtools. Applies to every
        # SECRET_KEYS member, not just opensearch_password.
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "opensearch_password", "value": "super-secret-pw-abc"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["applied"] is True
        assert "super-secret-pw-abc" not in body["value"]
        assert body["value"].startswith("***")

    def test_opensearch_url_rejects_aws_imds(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "opensearch_url", "value": "http://169.254.169.254/"},
        )
        assert response.status_code == 400
        assert "metadata" in response.json()["detail"].lower()

    def test_opensearch_url_rejects_gcp_metadata_hostname(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={
                "key": "opensearch_url",
                "value": "http://metadata.google.internal/",
            },
        )
        assert response.status_code == 400

    def test_opensearch_url_accepts_internal_docker_host(self, admin_client: TestClient):
        # Bundled docker hostname is legitimate — this validator is
        # lighter than the custom-provider path specifically so this
        # default works.
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "opensearch_url", "value": "http://opensearch:9200"},
        )
        assert response.status_code == 200

    def test_changing_opensearch_key_resets_cached_client(
        self, admin_client: TestClient, monkeypatch
    ):
        # set_setting should mutate settings and then admin.update_config
        # should drop the cached OpenSearch client so the next
        # get_search_client() call rebuilds against the new config.
        import backend.core.clients.search as search_client

        reset_calls = {"n": 0}

        def _spy_reset() -> None:
            reset_calls["n"] += 1

        monkeypatch.setattr(search_client, "reset_search_client", _spy_reset)

        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "opensearch_url", "value": "http://new-host:9200"},
        )
        assert response.status_code == 200
        assert reset_calls["n"] == 1

    def test_non_opensearch_key_does_not_reset_client(self, admin_client: TestClient, monkeypatch):
        import backend.core.clients.search as search_client

        reset_calls = {"n": 0}

        def _spy_reset() -> None:
            reset_calls["n"] += 1

        monkeypatch.setattr(search_client, "reset_search_client", _spy_reset)

        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "chunk_size_tokens", "value": 888},
        )
        assert response.status_code == 200
        assert reset_calls["n"] == 0


class TestObservabilityConfig:
    def test_otel_trace_viewer_url_requires_http_url(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "otel_trace_viewer_url", "value": "javascript:alert(1)"},
        )
        assert response.status_code == 400
        assert "http" in response.json()["detail"].lower()

    def test_otel_sample_ratio_must_be_between_zero_and_one(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={"key": "otel_sample_ratio", "value": 1.5},
        )
        assert response.status_code == 400
        assert "between 0 and 1" in response.json()["detail"]

    def test_otel_resource_attributes_are_editable(self, admin_client: TestClient):
        response = admin_client.patch(
            "/api/admin/config",
            json={
                "key": "otel_resource_attributes",
                "value": "deployment.environment=dev,cloud.region=us-east-2",
            },
        )
        assert response.status_code == 200
        assert response.json()["value"] == "deployment.environment=dev,cloud.region=us-east-2"


class TestBuildInfo:
    def test_requires_authentication(self, client: TestClient):
        assert client.get("/api/admin/build-info").status_code == 401

    def test_requires_admin(self, user_client: TestClient):
        assert user_client.get("/api/admin/build-info").status_code == 403

    def test_reports_null_sha_when_unset(self, admin_client: TestClient, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "git_sha", "")
        response = admin_client.get("/api/admin/build-info")
        assert response.status_code == 200
        body = response.json()
        assert body["git_sha"] is None
        assert body["api_version"] == settings.api_version

    def test_reports_baked_sha(self, admin_client: TestClient, monkeypatch):
        from backend.config import settings

        monkeypatch.setattr(settings, "git_sha", "cafe1234deadbeef")
        response = admin_client.get("/api/admin/build-info")
        assert response.status_code == 200
        assert response.json()["git_sha"] == "cafe1234deadbeef"
