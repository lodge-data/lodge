from __future__ import annotations

import uuid

import pytest

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.tables.storage.tenant import (
    DataTableTenantScopeError,
    datatable_storage_scope,
)


def test_datatable_storage_scope_binds_table_tenant_and_restores() -> None:
    tenant_id = uuid.uuid4()

    assert get_tenant_id() is None
    with datatable_storage_scope(tenant_id):
        assert get_tenant_id() == tenant_id
    assert get_tenant_id() is None


def test_datatable_storage_scope_accepts_matching_ambient_tenant() -> None:
    tenant_id = uuid.uuid4()

    with tenant_scope(tenant_id):
        with datatable_storage_scope(tenant_id):
            assert get_tenant_id() == tenant_id
        assert get_tenant_id() == tenant_id


def test_datatable_storage_scope_rejects_mismatched_ambient_tenant() -> None:
    with tenant_scope(uuid.uuid4()):
        with pytest.raises(DataTableTenantScopeError, match="does not match"):
            with datatable_storage_scope(uuid.uuid4()):
                pass


def test_datatable_storage_scope_rejects_unscoped_tenantless_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    with pytest.raises(DataTableTenantScopeError, match="requires a tenant-bound table"):
        with datatable_storage_scope(None):
            pass


def test_datatable_storage_scope_keeps_legacy_flat_storage_compatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "object_storage_tenant_scoped", False)
    with datatable_storage_scope(None):
        assert get_tenant_id() is None
