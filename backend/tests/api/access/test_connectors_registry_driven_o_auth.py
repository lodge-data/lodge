"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.connectors.accounts import ConnectorAccount
from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestRegistryDrivenOAuth:
    def _configure_google_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "google-client-id")
        monkeypatch.setattr(settings, "google_drive_client_secret", "google-client-secret")

    def _state_from_authorize_location(self, location: str) -> str:
        params = parse_qs(urlparse(location).query)
        state = params.get("state", [""])[0]
        assert state
        return state

    def test_connector_oauth_base_url_controls_provider_redirect_uri(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.config import settings

        self._configure_google_credentials(monkeypatch)
        monkeypatch.setattr(settings, "connector_oauth_base_url", "https://lodge.example.org/")

        response = admin_client.get(
            "/api/connectors/oauth/gmail/authorize",
            params={"project_id": str(project.id), "next": "/admin/connectors"},
            follow_redirects=False,
        )

        assert response.status_code == 307, response.text
        authorize_params = parse_qs(urlparse(response.headers["location"]).query)
        assert authorize_params["redirect_uri"] == [
            "https://lodge.example.org/api/connectors/oauth/gmail/callback"
        ]

    def test_frontend_url_controls_provider_redirect_uri_when_connector_base_unset(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.config import settings

        self._configure_google_credentials(monkeypatch)
        monkeypatch.setattr(settings, "connector_oauth_base_url", "")
        monkeypatch.setattr(settings, "frontend_url", "https://app.example.org/")

        response = admin_client.get(
            "/api/connectors/oauth/gmail/authorize",
            params={"project_id": str(project.id), "next": "/admin/connectors"},
            follow_redirects=False,
        )

        assert response.status_code == 307, response.text
        authorize_params = parse_qs(urlparse(response.headers["location"]).query)
        assert authorize_params["redirect_uri"] == [
            "https://app.example.org/api/connectors/oauth/gmail/callback"
        ]

    def test_gmail_oauth_resolves_provider_through_source_registry(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.config import settings

        self._configure_google_credentials(monkeypatch)
        monkeypatch.setattr(settings, "connector_oauth_base_url", "https://lodge.example.org")
        exchanged: list[str] = []

        def _fake_exchange(spec, code, code_verifier, redirect_uri, **_kwargs):
            exchanged.append(spec.key)
            assert code == "callback-code"
            assert code_verifier
            assert redirect_uri == "https://lodge.example.org/api/connectors/oauth/gmail/callback"
            return {"access_token": "short-lived", "refresh_token": "gmail-refresh"}

        monkeypatch.setattr(
            "backend.api.connectors.oauth.exchange_code_for_credentials",
            _fake_exchange,
        )

        authorize = admin_client.get(
            "/api/connectors/oauth/gmail/authorize",
            params={"project_id": str(project.id), "next": "/admin/connectors"},
            follow_redirects=False,
        )
        assert authorize.status_code == 307, authorize.text
        state = self._state_from_authorize_location(authorize.headers["location"])
        authorize_params = parse_qs(urlparse(authorize.headers["location"]).query)
        assert authorize_params["redirect_uri"] == [
            "https://lodge.example.org/api/connectors/oauth/gmail/callback"
        ]
        # openid and email name the Google account, so a reconnect can tell it apart.
        assert authorize_params["scope"] == [
            "https://www.googleapis.com/auth/gmail.readonly openid email"
        ]

        callback = admin_client.get(
            "/api/connectors/oauth/gmail/callback",
            params={"code": "callback-code", "state": state},
            follow_redirects=False,
        )
        assert callback.status_code == 302, callback.text
        assert callback.headers["location"].endswith("/admin/connectors")
        assert exchanged == ["gmail"]

        connector = db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.connector_type == "gmail")
        ).one()
        assert connector.display_name == "Gmail"
        assert decrypt_credentials(
            db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
        ) == {"refresh_token": "gmail-refresh"}

    def test_sign_in_records_the_scopes_google_granted(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        self._configure_google_credentials(monkeypatch)
        granted = (
            "https://www.googleapis.com/auth/drive.readonly "
            "https://www.googleapis.com/auth/spreadsheets"
        )
        monkeypatch.setattr(
            "backend.api.connectors.oauth.exchange_code_for_credentials",
            lambda *_args, **_kwargs: {
                "access_token": "short-lived",
                "refresh_token": "drive-refresh",
                "scope": granted,
            },
        )
        authorize = admin_client.get(
            "/api/connectors/oauth/google_drive/authorize",
            params={"project_id": str(project.id), "next": "/admin/connectors"},
            follow_redirects=False,
        )
        assert authorize.status_code == 307, authorize.text
        scope = parse_qs(urlparse(authorize.headers["location"]).query)["scope"]
        assert scope == ["https://www.googleapis.com/auth/drive.readonly openid email"]
        state = self._state_from_authorize_location(authorize.headers["location"])

        callback = admin_client.get(
            "/api/connectors/oauth/google_drive/callback",
            params={"code": "callback-code", "state": state},
            follow_redirects=False,
        )

        assert callback.status_code == 302, callback.text
        connector = db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.connector_type == "google_drive")
        ).one()
        assert decrypt_credentials(
            db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
        ) == {"refresh_token": "drive-refresh", "granted_scopes": granted.split()}

    def test_oauth_callback_binds_connector_to_pipeline_node(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.config import settings

        self._configure_google_credentials(monkeypatch)
        monkeypatch.setattr(settings, "connector_oauth_base_url", "https://lodge.example.org")

        def _fake_exchange(spec, code, code_verifier, redirect_uri, **_kwargs):
            assert spec.key == "gmail"
            assert code == "callback-code"
            assert code_verifier
            assert redirect_uri == "https://lodge.example.org/api/connectors/oauth/gmail/callback"
            return {"access_token": "short-lived", "refresh_token": "pipeline-gmail-refresh"}

        monkeypatch.setattr(
            "backend.api.connectors.oauth.exchange_code_for_credentials",
            _fake_exchange,
        )

        created = admin_client.post(
            "/api/admin/pipelines/definitions",
            json={
                "project_id": str(project.id),
                "name": f"OAuth pipeline {uuid.uuid4()}",
                "status": "active",
                "nodes": [
                    {
                        "node_key": "sync_gmail",
                        "node_type": "connector_sync",
                        "display_name": "Gmail",
                        "enabled": False,
                        "config": {
                            "connector_type": "gmail",
                            "dispatch_mode": "pipeline",
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "manual",
                        "trigger_type": "manual",
                        "display_name": "Manual run",
                        "config": {},
                    }
                ],
            },
        )
        assert created.status_code == 201, created.text
        definition_id = created.json()["id"]

        authorize = admin_client.get(
            "/api/connectors/oauth/gmail/authorize",
            params={
                "project_id": str(project.id),
                "next": f"/admin/pipelines/{definition_id}",
                "pipeline_definition_id": definition_id,
                "pipeline_node_key": "sync_gmail",
            },
            follow_redirects=False,
        )
        assert authorize.status_code == 307, authorize.text
        state = self._state_from_authorize_location(authorize.headers["location"])

        callback = admin_client.get(
            "/api/connectors/oauth/gmail/callback",
            params={"code": "callback-code", "state": state},
            follow_redirects=False,
        )

        assert callback.status_code == 302, callback.text
        assert callback.headers["location"].endswith(f"/admin/pipelines/{definition_id}")
        connector = db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.connector_type == "gmail")
        ).one()
        assert decrypt_credentials(
            db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
        ) == {"refresh_token": "pipeline-gmail-refresh"}
        read = admin_client.get(f"/api/admin/pipelines/definitions/{definition_id}")
        assert read.status_code == 200, read.text
        node = read.json()["nodes"][0]
        assert node["enabled"] is True
        assert node["config"]["connector_id"] == str(connector.id)
        assert node["config"]["connector_type"] == "gmail"
        assert node["config"]["dispatch_mode"] == "pipeline"

    def test_notion_oauth_stores_access_token_when_provider_has_no_refresh_token(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.config import settings

        monkeypatch.setattr(settings, "notion_client_id", "notion-client-id")
        monkeypatch.setattr(settings, "notion_client_secret", "notion-client-secret")

        def _fake_exchange(spec, code, code_verifier, redirect_uri, **_kwargs):
            assert spec.key == "notion"
            assert code == "callback-code"
            assert code_verifier
            assert redirect_uri.endswith("/api/connectors/oauth/notion/callback")
            return {"access_token": "notion-workspace-token"}

        monkeypatch.setattr(
            "backend.api.connectors.oauth.exchange_code_for_credentials",
            _fake_exchange,
        )

        authorize = admin_client.get(
            "/api/connectors/oauth/notion/authorize",
            params={"project_id": str(project.id), "next": "/admin/connectors"},
            follow_redirects=False,
        )
        assert authorize.status_code == 307, authorize.text
        state = self._state_from_authorize_location(authorize.headers["location"])

        callback = admin_client.get(
            "/api/connectors/oauth/notion/callback",
            params={"code": "callback-code", "state": state},
            follow_redirects=False,
        )
        assert callback.status_code == 302, callback.text

        connector = db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.connector_type == "notion")
        ).one()
        assert connector.display_name == "Notion"
        assert decrypt_credentials(
            db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
        ) == {"access_token": "notion-workspace-token"}


class TestTenantOAuthClient:
    """A tenant can bring its own OAuth app registration for connectors."""

    def _own_tenant(self, db_session: Session, project: Project) -> None:
        from backend.modules.tenants.service import create_tenant

        tenant = create_tenant(db_session, name="Acme", slug="acme-oauth")
        project.tenant_id = tenant.id
        db_session.add(project)
        db_session.commit()

    def _store_tenant_client(self, db_session: Session, project: Project) -> None:
        from backend.modules.tenants.secrets import set_secret

        self._own_tenant(db_session, project)
        set_secret(
            db_session, tenant_id=project.tenant_id, key="oauth.google.client_id", value="tenant-id"
        )
        set_secret(
            db_session,
            tenant_id=project.tenant_id,
            key="oauth.google.client_secret",
            value="tenant-secret",
        )
        db_session.commit()

    def test_the_tenant_client_signs_in_and_is_recorded_on_the_connector(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.config import settings

        monkeypatch.setattr(settings, "google_drive_client_id", "deployment-id")
        monkeypatch.setattr(settings, "google_drive_client_secret", "deployment-secret")
        self._store_tenant_client(db_session, project)
        exchanged_with: list[object] = []

        def _fake_exchange(spec, code, code_verifier, redirect_uri, *, tenant_id=None, state=None):
            exchanged_with.append(tenant_id)
            return {"refresh_token": "gmail-refresh"}

        monkeypatch.setattr(
            "backend.api.connectors.oauth.exchange_code_for_credentials", _fake_exchange
        )

        authorize = admin_client.get(
            "/api/connectors/oauth/gmail/authorize",
            params={"project_id": str(project.id)},
            follow_redirects=False,
        )
        assert authorize.status_code == 307, authorize.text
        params = parse_qs(urlparse(authorize.headers["location"]).query)
        assert params["client_id"] == ["tenant-id"]

        callback = admin_client.get(
            "/api/connectors/oauth/gmail/callback",
            params={"code": "c", "state": params["state"][0]},
            follow_redirects=False,
        )
        assert callback.status_code == 302, callback.text
        assert exchanged_with == [project.tenant_id]
        connector = db_session.exec(
            select(ConnectorConfig).where(ConnectorConfig.connector_type == "gmail")
        ).one()
        assert decrypt_credentials(
            db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
        ) == {
            "refresh_token": "gmail-refresh",
            "oauth_client_tenant_id": str(project.tenant_id),
        }

    def test_a_half_configured_tenant_client_is_refused_not_bypassed(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from backend.config import settings
        from backend.modules.tenants.secrets import set_secret

        monkeypatch.setattr(settings, "google_drive_client_id", "deployment-id")
        monkeypatch.setattr(settings, "google_drive_client_secret", "deployment-secret")
        self._own_tenant(db_session, project)
        set_secret(
            db_session, tenant_id=project.tenant_id, key="oauth.google.client_id", value="tenant-id"
        )
        db_session.commit()

        authorize = admin_client.get(
            "/api/connectors/oauth/gmail/authorize",
            params={"project_id": str(project.id)},
            follow_redirects=False,
        )
        assert authorize.status_code == 503
        assert "sign-in is unavailable" in authorize.json()["detail"]
