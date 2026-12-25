"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.connectors.accounts import ConnectorAccount
from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestGenericCreateConnector:
    """The generic POST /api/connectors used by the schema-driven
    Add Connector dialog. Locks the validation gates that protect
    against (a) creating an OAuth source through the wrong endpoint,
    (b) bypassing the source's own config validators, and (c)
    crossing project boundaries."""

    def _good_postgres_body(self, project_id: str) -> dict:
        return {
            "project_id": project_id,
            "connector_type": "postgres_readonly",
            "display_name": "Test PG",
            "config": {
                "host": "db.test.local",
                "port": 5432,
                "database": "appdb",
                "username": "reader",
                "schema": "public",
                "tables": ["users"],
            },
            "credentials": {
                "password": "sentinel-password-not-a-real-secret",
            },
        }

    def test_create_postgres_via_generic_endpoint(
        self, admin_client: TestClient, project, db_session
    ):
        response = admin_client.post(
            "/api/connectors",
            json=self._good_postgres_body(str(project.id)),
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["connector_type"] == "postgres_readonly"
        assert body["display_name"] == "Test PG"
        from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineTrigger

        # A connection is credentials only: creating one creates no pipeline
        # and no schedule.
        assert "auto_sync_enabled" not in body
        assert db_session.get(ConnectorConfig, uuid.UUID(body["id"])) is not None
        assert db_session.exec(select(ManagedPipelineDefinition)).all() == []
        assert db_session.exec(select(ManagedPipelineTrigger)).all() == []

    def test_create_openalex_via_generic_endpoint(
        self, admin_client: TestClient, project, async_redis
    ):
        del async_redis
        response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "openalex",
                "display_name": "OpenAlex Demo",
                "config": {
                    "query": "artificial intelligence governance",
                    "from_year": 2020,
                    "to_year": 2026,
                    "max_works": 5,
                    "create_tables": True,
                },
                "credentials": {},
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["connector_type"] == "openalex"
        assert body["display_name"] == "OpenAlex Demo"

    def test_create_arxiv_via_generic_endpoint(
        self, admin_client: TestClient, project, async_redis
    ):
        del async_redis
        response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "arxiv",
                "display_name": "arXiv Demo",
                "config": {
                    "query": "large language models",
                    "category": "cs.CL",
                    "from_year": 2020,
                    "to_year": 2026,
                    "max_results": 5,
                },
                "credentials": {},
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["connector_type"] == "arxiv"
        assert body["display_name"] == "arXiv Demo"

    def test_create_courtlistener_recap_via_generic_endpoint(
        self, admin_client: TestClient, project, db_session: Session, async_redis
    ):
        del async_redis
        response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "courtlistener_recap",
                "display_name": "RECAP docket",
                "config": {
                    "resource": "docket_entries",
                    "docket_id": 69510553,
                    "max_records_per_sync": 25,
                },
                "credentials": {"api_token": "test-token"},
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["connector_type"] == "courtlistener_recap"
        assert body["display_name"] == "RECAP docket"
        connector = db_session.get(ConnectorConfig, uuid.UUID(body["id"]))
        assert connector is not None
        assert connector.config_json["resource"] == "docket_entries"
        assert (
            decrypt_credentials(
                db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
            )["api_token"]
            == "test-token"
        )

        list_response = admin_client.get(
            "/api/connectors",
            params={"project_id": str(project.id)},
        )
        assert list_response.status_code == 200, list_response.text
        assert any(item["id"] == body["id"] for item in list_response.json())

    def test_create_connector_can_reuse_existing_same_project_credentials_without_broadening_scope(
        self, admin_client: TestClient, project, db_session: Session, async_redis
    ):
        del async_redis
        credential_source_response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "courtlistener_recap",
                "display_name": "CourtListener credentials",
                "config": {"resource": "dockets", "docket_id": 69510553},
                "credentials": {"api_token": "saved-token"},
            },
        )
        assert credential_source_response.status_code == 200, credential_source_response.text
        credential_source_id = credential_source_response.json()["id"]

        response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "courtlistener_recap",
                "display_name": "RECAP dockets",
                "config": {
                    "resource": "dockets",
                    "docket_id": 69510553,
                },
                "credentials": {},
                "reuse_credentials_from_connector_id": credential_source_id,
            },
        )

        assert response.status_code == 200, response.text
        connector = db_session.get(ConnectorConfig, uuid.UUID(response.json()["id"]))
        assert connector is not None
        assert connector.config_json["resource"] == "dockets"
        assert (
            decrypt_credentials(
                db_session.get(ConnectorAccount, connector.account_id).credentials_encrypted
            )["api_token"]
            == "saved-token"
        )

    def test_oauth_source_rejected_with_400(self, admin_client: TestClient, project):
        response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "google_drive",
                "display_name": "Drive",
                "config": {},
                "credentials": {},
            },
        )
        assert response.status_code == 400
        assert "OAuth flow" in response.json()["detail"]

    def test_unknown_connector_type_is_400(self, admin_client: TestClient, project):
        response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "does_not_exist",
                "display_name": "ghost",
                "config": {},
                "credentials": {},
            },
        )
        assert response.status_code == 400
        assert "Unknown connector_type" in response.json()["detail"]

    def test_invalid_postgres_config_returns_400(self, admin_client: TestClient, project):
        body = self._good_postgres_body(str(project.id))
        body["config"]["tables"] = []  # empty allowlist → PostgresConfigError
        response = admin_client.post("/api/connectors", json=body)
        assert response.status_code == 400
        assert "tables" in response.json()["detail"]

    def test_missing_password_returns_400(self, admin_client: TestClient, project):
        body = self._good_postgres_body(str(project.id))
        body["credentials"] = {}
        response = admin_client.post("/api/connectors", json=body)
        assert response.status_code == 400
        assert "password" in response.json()["detail"]

    def test_missing_courtlistener_token_returns_400(self, admin_client: TestClient, project):
        response = admin_client.post(
            "/api/connectors",
            json={
                "project_id": str(project.id),
                "connector_type": "courtlistener_recap",
                "display_name": "RECAP",
                "config": {"resource": "recap_documents"},
                "credentials": {},
            },
        )
        assert response.status_code == 400
        assert "api_token" in response.json()["detail"]

    def test_create_does_not_leak_credentials_in_error(self, admin_client: TestClient, project):
        """Source __init__ error messages must NOT echo any credential
        value back to the client. Reflecting the password into a 400
        detail would leak the credential in browser devtools history,
        proxy logs, and any error-monitoring agent the operator runs.

        We submit a uniquely-shaped sentinel password and a config
        that triggers PostgresConfigError, then assert the sentinel
        does not appear anywhere in the response body.
        """
        sentinel = "SENTINEL-PASSWORD-MUST-NOT-APPEAR-IN-ERROR-VALUE"
        body = self._good_postgres_body(str(project.id))
        body["credentials"]["password"] = sentinel
        body["config"]["tables"] = []  # forces PostgresConfigError("tables...")
        response = admin_client.post("/api/connectors", json=body)
        assert response.status_code == 400
        assert sentinel not in response.text

    def test_connector_inherits_project_tenant(
        self, admin_client: TestClient, project, db_session: Session
    ):
        # Pin: connector.tenant_id is bound to the project's tenant,
        # not the request actor's tenant. Stamp the project with a
        # specific tenant, create a connector via the API, and
        # assert the row carries that tenant — independent of who
        # made the request.
        from backend.models.tenants.tenants import Tenant

        tenant = Tenant(name="Connection tenant", slug="connection-tenant")
        db_session.add(tenant)
        db_session.flush()
        project_tenant = tenant.id
        project.tenant_id = project_tenant
        db_session.add(project)
        db_session.commit()

        response = admin_client.post(
            "/api/connectors",
            json=self._good_postgres_body(str(project.id)),
        )
        assert response.status_code == 200, response.text
        connector_id = uuid.UUID(response.json()["id"])

        connector = db_session.get(ConnectorConfig, connector_id)
        assert connector is not None
        assert connector.tenant_id == project_tenant
