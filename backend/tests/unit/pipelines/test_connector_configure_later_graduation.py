"""Unit tests for configure-later connector graduation.

A connector the agent creates as a placeholder (status ``configuration_required``)
must flip to ``active`` once the operator supplies what the connector itself
requires: credentials for credentialed sources (S3), or required row config for
no-auth sources (CoinGecko). It must never touch a connector in any other status.
"""

from __future__ import annotations

import uuid

import pytest

from backend.api.connectors.update import _graduate_configured_connector
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig

pytestmark = pytest.mark.unit


def _connector(
    *,
    connector_type: str,
    status: str,
    config: dict | None = None,
    credentials: dict | None = None,
) -> ConnectorConfig:
    return ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        connector_type=connector_type,
        display_name=f"{connector_type} test",
        credentials_encrypted=encrypt_credentials(credentials or {}),
        config_json=config or {},
        status=status,
    )


def test_s3_graduates_once_credentials_present() -> None:
    connector = _connector(
        connector_type="s3",
        status="configuration_required",
        config={"bucket": "b", "region": "us-east-1"},
        credentials={"access_key_id": "AKIA", "secret_access_key": "secret"},
    )
    _graduate_configured_connector(connector)
    assert connector.status == "active"


def test_s3_stays_configure_later_without_credentials() -> None:
    connector = _connector(
        connector_type="s3",
        status="configuration_required",
        config={"bucket": "b", "region": "us-east-1"},
        credentials={},
    )
    _graduate_configured_connector(connector)
    assert connector.status == "configuration_required"


def test_s3_graduates_on_credentials_supplied_argument() -> None:
    # The /credentials endpoint passes the freshly-supplied credentials before
    # they are re-encrypted onto the row; graduation must honor that argument.
    connector = _connector(
        connector_type="s3",
        status="configuration_required",
        config={"bucket": "b", "region": "us-east-1"},
        credentials={},
    )
    _graduate_configured_connector(
        connector,
        credentials={"access_key_id": "AKIA", "secret_access_key": "secret"},
    )
    assert connector.status == "active"


def test_noauth_source_graduates_once_required_config_present() -> None:
    connector = _connector(
        connector_type="coingecko",
        status="configuration_required",
        config={"coin_ids": ["bitcoin"]},
        credentials={},
    )
    _graduate_configured_connector(connector)
    assert connector.status == "active"


def test_azure_blob_graduates_with_scope_and_ambient_identity() -> None:
    connector = _connector(
        connector_type="azure_blob",
        status="configuration_required",
        config={
            "account_url": "https://lodgetest.blob.core.windows.net",
            "container": "imports",
        },
        credentials={},
    )
    _graduate_configured_connector(connector)
    assert connector.status == "active"


def test_noauth_source_stays_configure_later_without_required_config() -> None:
    connector = _connector(
        connector_type="coingecko",
        status="configuration_required",
        config={},
        credentials={},
    )
    _graduate_configured_connector(connector)
    assert connector.status == "configuration_required"


@pytest.mark.parametrize("status", ["active", "error", "disconnected"])
def test_non_configure_later_status_is_never_touched(status: str) -> None:
    connector = _connector(
        connector_type="s3",
        status=status,
        config={},
        credentials={"access_key_id": "AKIA", "secret_access_key": "secret"},
    )
    _graduate_configured_connector(connector)
    assert connector.status == status
