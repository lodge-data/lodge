"""Pin: ConnectorConfig.tenant_id is bound to the parent project's
tenant, not the request actor's tenant.

The model itself defaults to None (legacy TenantMixin); the API
endpoints stamp ``tenant_id=project.tenant_id`` after
``verify_project_access`` returns the project. This decouples
connector tenancy from the actor's contextvar tenancy, which can
diverge for admins acting cross-tenant or for callers smuggling
``X-Tenant-Id`` headers."""

from __future__ import annotations

import uuid

import pytest

from backend.models.connectors.configs import ConnectorConfig

pytestmark = pytest.mark.unit


def test_default_tenant_id_is_none() -> None:
    # Model itself does not auto-stamp; the API layer is responsible
    # for binding tenant_id to the project's tenant.
    chunk = ConnectorConfig(
        project_id=uuid.uuid4(),
        connector_type="google_drive",
        display_name="test",
        credentials_encrypted="encrypted-blob",
    )
    assert chunk.tenant_id is None


def test_explicit_tenant_id_preserved() -> None:
    explicit = uuid.uuid4()
    chunk = ConnectorConfig(
        project_id=uuid.uuid4(),
        tenant_id=explicit,
        connector_type="google_drive",
        display_name="test",
        credentials_encrypted="encrypted-blob",
    )
    assert chunk.tenant_id == explicit
