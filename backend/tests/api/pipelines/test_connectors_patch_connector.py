"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from unittest.mock import patch

from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


@pytest.fixture
def gmail_account(db_session, project, admin_user):
    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.models.connectors.accounts import ConnectorAccount

    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=admin_user.id,
        connector_type="gmail",
        display_name="Gmail",
        status="active",
        credentials_encrypted=encrypt_credentials({"refresh_token": "test-only-token"}),
        resource_config={"label_ids": ["SENT", "INBOX"]},
    )
    db_session.add(account)
    db_session.flush()
    return account


def test_sharing_and_unattended_access_survive_reload(admin_client, project, gmail_account):
    account = gmail_account
    response = admin_client.put(
        f"/api/connectors/accounts/{account.id}/access",
        json={
            "project_id": str(project.id),
            "audience": "projects",
            "project_ids": [str(project.id)],
            "allowed_actions": ["read"],
            "background_enabled": True,
            "resource_config": account.resource_config,
        },
    )
    assert response.status_code == 200, response.text
    response = admin_client.get("/api/connectors/accounts", params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    saved = next(row for row in response.json()["accounts"] if row["id"] == str(account.id))
    assert saved["audience"] == "projects"
    assert saved["project_ids"] == [str(project.id)]
    assert saved["background_enabled"] is True


class TestPatchConnector:
    def test_accept_valid_ingest_config(self, admin_client: TestClient, connector: ConnectorConfig):
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={
                "config_json": {
                    "ingest": {
                        "documents": "extract",
                        "spreadsheets": "tables",
                        "images": "register",
                    }
                }
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["config_json"]["ingest"]["spreadsheets"] == "tables"

    def test_accept_valid_ingest_overrides(
        self, admin_client: TestClient, connector: ConnectorConfig
    ):
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={
                "config_json": {
                    "ingest": {"documents": "extract"},
                    "ingest_overrides": {
                        "folders": {"Studies/Interviews": {"documents": "off"}},
                        "sources": {"provider-file-id": {"documents": "extract"}},
                    },
                }
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        overrides = body["config_json"]["ingest_overrides"]
        assert overrides["folders"]["Studies/Interviews"]["documents"] == "off"
        assert overrides["sources"]["provider-file-id"]["documents"] == "extract"

    def test_reject_unknown_ingest_category(
        self, admin_client: TestClient, connector: ConnectorConfig
    ):
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={"config_json": {"ingest": {"garbage_category": "extract"}}},
        )
        assert response.status_code == 400

    def test_reject_invalid_ingest_override_mode(
        self, admin_client: TestClient, connector: ConnectorConfig
    ):
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={
                "config_json": {
                    "ingest_overrides": {"folders": {"Studies": {"documents": "tables"}}}
                }
            },
        )
        assert response.status_code == 400

    def test_reject_cross_category_mode(self, admin_client: TestClient, connector: ConnectorConfig):
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={"config_json": {"ingest": {"documents": "tables"}}},
        )
        assert response.status_code == 400

    def test_gmail_sync_settings_accept_label_names_without_expanding_reach(
        self, admin_client, db_session, project, gmail_account
    ):
        from backend.core.connectors.security.grants import bind_account

        account = gmail_account
        connector = ConnectorConfig(
            project_id=project.id,
            tenant_id=project.tenant_id,
            connector_type="gmail",
            display_name="Gmail",
            status="active",
            config_json=account.resource_config,
        )
        bind_account(connector, account)
        db_session.add(connector)
        db_session.commit()
        url = f"/api/connectors/{connector.id}"
        config = {"label_ids": ["SENT"], "resource_labels": {"SENT": "Sent"}}
        response = admin_client.patch(url, json={"config_json": config})
        assert response.status_code == 200, response.text
        assert response.json()["config_json"] == config

        # A teammate, a key or an agent cannot reach past what the owner chose.
        broadened = {"label_ids": [], "resource_labels": {}}
        chosen = dict(account.resource_config)
        with patch("backend.api.connectors.update._apply_owner_choice"):
            response = admin_client.patch(url, json={"config_json": broadened})
        assert response.status_code == 403, response.text

        # The owner, signed in, can go back to every label.
        response = admin_client.patch(url, json={"config_json": broadened})
        assert response.status_code == 200, response.text
        db_session.refresh(account)
        assert chosen["label_ids"] and not account.resource_config.get("label_ids")

    def test_reject_unknown_config_key(self, admin_client: TestClient, connector: ConnectorConfig):
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={"config_json": {"arbitrary_field": "hello"}},
        )
        assert response.status_code == 400

    def test_reject_invalid_folder_id_format(
        self, admin_client: TestClient, connector: ConnectorConfig
    ):
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={"config_json": {"folder_id": "../../etc/passwd"}},
        )
        assert response.status_code == 400

    @pytest.mark.parametrize(
        "field",
        [
            {"sync_interval_minutes": 60},
            {"auto_sync_enabled": True},
            {"next_sync_at": "2026-01-01T00:00:00Z"},
        ],
    )
    def test_a_connection_has_no_schedule_to_patch(
        self, admin_client: TestClient, connector: ConnectorConfig, field: dict
    ):
        response = admin_client.patch(f"/api/connectors/{connector.id}", json=field)
        assert response.status_code == 422, response.text

    def test_patch_rejects_semantically_invalid_coingecko_config(
        self, admin_client: TestClient, coingecko_connector: ConnectorConfig
    ):
        """Empty coin_ids passes JSON Schema (it's still a list) but
        fails CoinGeckoSource.__init__'s non-empty check. Semantic
        validation in PATCH should catch this and return 400 rather
        than letting the row save and fail at sync time."""
        response = admin_client.patch(
            f"/api/connectors/{coingecko_connector.id}",
            json={"config_json": {"coin_ids": []}},
        )
        assert response.status_code == 400, response.text
        assert "coin_ids" in response.json()["detail"]

    def test_patch_clears_terminal_error_state_on_valid_config(
        self,
        admin_client: TestClient,
        db_session: Session,
        coingecko_connector: ConnectorConfig,
    ):
        """A successful config edit on an errored connector should
        unstick it: clear last_error_kind, reset consecutive_failures,
        and flip status back to 'active' so pipelines that use it run
        it again on their own triggers."""
        coingecko_connector.status = "error"
        coingecko_connector.last_error_kind = "config_invalid"
        coingecko_connector.consecutive_failures = 3
        db_session.add(coingecko_connector)
        db_session.commit()

        response = admin_client.patch(
            f"/api/connectors/{coingecko_connector.id}",
            json={"config_json": {"coin_ids": ["bitcoin", "ethereum"]}},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "active"
        assert body["last_error_kind"] is None
        assert body["consecutive_failures"] == 0
        assert "next_sync_at" not in body

    def test_patch_does_not_leak_credentials_in_validation_error(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ):
        """PATCH semantic validation calls Source.__init__ with the
        connector's stored credentials (decrypted). If the Source's
        __init__ ever embedded credentials in its raised error message,
        ``str(exc)`` would surface them in the 400 response, defeating
        the encrypted-storage protection. Mirror of the POST test
        ``test_create_does_not_leak_credentials_in_error``."""
        from backend.core.connectors.security.crypto import encrypt_credentials

        sentinel = "SENTINEL-PASSWORD-MUST-NOT-APPEAR-IN-PATCH-ERROR"
        connector = ConnectorConfig(
            id=uuid.uuid4(),
            project_id=project.id,
            connector_type="postgres_readonly",
            display_name="leak test",
            credentials_encrypted=encrypt_credentials({"password": sentinel}),
            status="active",
            config_json={
                "host": "db.test.local",
                "port": 5432,
                "database": "appdb",
                "username": "reader",
                "schema": "public",
                "tables": ["users"],
            },
        )
        db_session.add(connector)
        db_session.commit()

        # Empty tables triggers PostgresConfigError in Source.__init__.
        response = admin_client.patch(
            f"/api/connectors/{connector.id}",
            json={
                "config_json": {
                    "host": "db.test.local",
                    "port": 5432,
                    "database": "appdb",
                    "username": "reader",
                    "schema": "public",
                    "tables": [],
                }
            },
        )
        assert response.status_code == 400, response.text
        assert sentinel not in response.text

    def test_patch_does_not_reset_active_connector(
        self,
        admin_client: TestClient,
        db_session: Session,
        coingecko_connector: ConnectorConfig,
    ):
        """Recovery branch must only fire when prev_status == 'error'.
        Patching config on a healthy connector shouldn't churn its
        last_error_at history or other state."""
        last_error_at = datetime(2026, 5, 1, 9, 15, 0, tzinfo=timezone.utc)
        coingecko_connector.last_error_at = last_error_at
        db_session.add(coingecko_connector)
        db_session.commit()

        response = admin_client.patch(
            f"/api/connectors/{coingecko_connector.id}",
            json={"config_json": {"coin_ids": ["bitcoin", "ethereum"]}},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "active"
        # Compare as datetimes so naive (SQLModel.metadata schema) and aware
        # (migration TIMESTAMP WITH TIME ZONE) serializations both work.
        returned = datetime.fromisoformat(body["last_error_at"])
        if returned.tzinfo is None:
            returned = returned.replace(tzinfo=timezone.utc)
        assert returned == last_error_at
