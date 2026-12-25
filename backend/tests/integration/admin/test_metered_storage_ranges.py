"""Footer reads retain metering admission for metadata and each provider range."""

from contextlib import contextmanager

import pytest

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import operation
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend


def test_range_reader_cannot_bypass_storage_operation_admission(db_session, monkeypatch, tmp_path):
    tenant = Tenant(
        name="Range operations",
        slug="range-operations",
        settings_json={"resources": {"allowances": [{"metric": "storage_operations", "limit": 2}]}},
    )
    db_session.add(tenant)
    db_session.flush()

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(operation, "get_control_session", session_scope)
    raw = LocalFilesystemBackend(tmp_path)
    raw.put(f"tenants/{tenant.id}/file", b"0123456789")
    backend = TenantScopedBackend(MeteredStorageBackend(raw))
    with tenant_scope(tenant.id):
        reader = backend.range_reader("file")  # Size is one admitted operation.
        assert reader.read(2, 3) == b"234"
        assert reader.downloaded_bytes == 3
        with pytest.raises(AdmissionRefused):
            reader.read(0, 1)
        assert reader.downloaded_bytes == 3


def test_second_reader_of_the_same_key_pays_no_size_operation(db_session, monkeypatch, tmp_path):
    """A blob's stored size is immutable per key; readers after the first
    reuse it instead of spending a provider HEAD and an admission each."""
    tenant = Tenant(
        name="Range size reuse",
        slug="range-size-reuse",
        settings_json={"resources": {"allowances": [{"metric": "storage_operations", "limit": 3}]}},
    )
    db_session.add(tenant)
    db_session.flush()

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(operation, "get_control_session", session_scope)
    raw = LocalFilesystemBackend(tmp_path)
    raw.put(f"tenants/{tenant.id}/file", b"0123456789")
    backend = TenantScopedBackend(MeteredStorageBackend(raw))
    with tenant_scope(tenant.id):
        first = backend.range_reader("file")  # size: operation 1
        assert first.read(0, 2) == b"01"  # operation 2
        second = backend.range_reader("file")  # size served from the cache
        assert second.size == 10
        assert second.read(8, 2) == b"89"  # operation 3
        with pytest.raises(AdmissionRefused):
            second.read(0, 1)
        backend.delete("file")  # forgets the size; delete is not enforced
        raw.put(f"tenants/{tenant.id}/file", b"01234")
        with pytest.raises(AdmissionRefused):
            backend.range_reader("file")  # size must be looked up again
