"""Storage operations inside a request share block reservations with exact totals."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from sqlmodel import select

from backend.core.middleware.tenant_context import tenant_scope
from backend.enterprise.metering.quotas import _period_cutoff
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering import operation, request_lease
from backend.modules.metering.admission import AdmissionRefused, committed_usage
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

pytestmark = pytest.mark.integration


def _tenant(db_session, slug: str, allowances: list[dict]) -> Tenant:
    tenant = Tenant(name=slug, slug=slug, settings_json={"resources": {"allowances": allowances}})
    db_session.add(tenant)
    db_session.flush()
    return tenant


@pytest.fixture
def storage(db_session, monkeypatch, tmp_path):
    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(operation, "get_control_session", session_scope)
    monkeypatch.setattr(request_lease, "get_control_session", session_scope)

    def make(tenant: Tenant) -> TenantScopedBackend:
        raw = LocalFilesystemBackend(tmp_path)
        raw.put(f"tenants/{tenant.id}/file", b"0123456789")
        return TenantScopedBackend(MeteredStorageBackend(raw))

    return make


def _usage(db_session, tenant: Tenant) -> tuple[int, int]:
    since = _period_cutoff("total", datetime.now(timezone.utc))
    return committed_usage(
        db_session, tenant_id=tenant.id, metric="storage_operations", since=since
    )


def _admissions(db_session, tenant: Tenant) -> list[UsageAdmission]:
    return list(
        db_session.exec(
            select(UsageAdmission).where(
                UsageAdmission.tenant_id == tenant.id,
                UsageAdmission.metric == "storage_operations",
            )
        ).all()
    )


def test_a_request_counts_every_operation_in_a_few_reservations(db_session, storage):
    tenant = _tenant(db_session, "lease-exact", [])
    backend = storage(tenant)
    token = request_lease.open_lease()
    with tenant_scope(tenant.id):
        for _ in range(request_lease.BLOCK + 8):
            assert backend.get("file") == b"0123456789"
    request_lease.settle_lease(request_lease.detach_lease(token))

    assert _usage(db_session, tenant) == (request_lease.BLOCK + 8, 0)
    rows = _admissions(db_session, tenant)
    # Two blocks instead of one admission per call, each settled for what it covered.
    assert sorted(row.actual for row in rows) == [8, request_lease.BLOCK]
    assert all(row.status == "completed" for row in rows)


def test_the_cap_is_as_exact_as_per_call_metering(db_session, storage):
    tenant = _tenant(db_session, "lease-cap", [{"metric": "storage_operations", "limit": 5}])
    backend = storage(tenant)
    token = request_lease.open_lease()
    with tenant_scope(tenant.id):
        for _ in range(5):
            backend.get("file")
        with pytest.raises(AdmissionRefused):
            backend.get("file")
    request_lease.settle_lease(request_lease.detach_lease(token))

    assert _usage(db_session, tenant) == (5, 0)


def test_operations_after_the_request_meter_per_call(db_session, storage):
    tenant = _tenant(db_session, "lease-after", [])
    backend = storage(tenant)
    token = request_lease.open_lease()
    lease = request_lease.current_lease()
    with tenant_scope(tenant.id):
        backend.get("file")
    request_lease.settle_lease(request_lease.detach_lease(token))
    assert lease is not None and lease.closed
    # A thread that outlives its request still holds the closed lease object.
    with tenant_scope(tenant.id):
        assert not lease.take(
            metric="storage_operations",
            tenant_id=tenant.id,
            project_id=None,
            quantity=1,
            enforce=True,
        )
        backend.get("file")

    assert _usage(db_session, tenant) == (2, 0)
    assert sorted(row.actual for row in _admissions(db_session, tenant)) == [1, 1]


def test_without_a_request_nothing_changes(db_session, storage):
    tenant = _tenant(db_session, "lease-none", [])
    backend = storage(tenant)
    assert request_lease.current_lease() is None
    with tenant_scope(tenant.id):
        for _ in range(3):
            backend.get("file")

    assert _usage(db_session, tenant) == (3, 0)
    assert len(_admissions(db_session, tenant)) == 3


def test_a_full_block_is_settled_before_the_request_ends(db_session, storage):
    """A crash mid-request can lose at most the current partial block."""
    tenant = _tenant(db_session, "lease-rollover", [])
    backend = storage(tenant)
    token = request_lease.open_lease()
    with tenant_scope(tenant.id):
        for _ in range(request_lease.BLOCK + 1):
            backend.get("file")
        settled = [row.actual for row in _admissions(db_session, tenant) if row.actual is not None]
        assert settled == [request_lease.BLOCK]
    request_lease.settle_lease(request_lease.detach_lease(token))
    assert _usage(db_session, tenant) == (request_lease.BLOCK + 1, 0)


def test_an_old_block_rolls_over(db_session, storage, monkeypatch):
    tenant = _tenant(db_session, "lease-age", [])
    backend = storage(tenant)
    monkeypatch.setattr(request_lease, "BLOCK_MAX_AGE_S", 0.0)
    token = request_lease.open_lease()
    with tenant_scope(tenant.id):
        for _ in range(3):
            backend.get("file")
    request_lease.settle_lease(request_lease.detach_lease(token))
    assert _usage(db_session, tenant) == (3, 0)
    assert sorted(row.actual for row in _admissions(db_session, tenant)) == [1, 1, 1]


def test_a_request_settles_its_storage_with_its_own_reservation(db_session, storage, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.core.middleware import resource_metering

    tenant = _tenant(db_session, "lease-request", [])
    backend = storage(tenant)

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(resource_metering, "get_control_session", session_scope)
    app = FastAPI()

    @app.get("/read")
    def read() -> dict:
        with tenant_scope(tenant.id):
            for _ in range(5):
                backend.get("file")
        return {"ok": True}

    app.add_middleware(resource_metering.ResourceMeteringMiddleware)
    with TestClient(app) as client:
        assert client.get("/read").status_code == 200
    assert _usage(db_session, tenant) == (5, 0)
    assert [row.actual for row in _admissions(db_session, tenant)] == [5]


@pytest.mark.parametrize("limit,reads", [(None, 40), (5, 5)])
def test_encrypted_downloads_share_lease_and_enforce_exact_cap(
    db_session, monkeypatch, tmp_path, limit, reads
):
    import io

    from cryptography.fernet import Fernet

    from backend.modules.object_storage.cipher import FernetCipher
    from backend.modules.object_storage.encrypted import EncryptingBackend

    allowances = [] if limit is None else [{"metric": "storage_operations", "limit": limit}]
    tenant = _tenant(db_session, "encrypted-lease", allowances)
    raw = LocalFilesystemBackend(tmp_path)
    cipher = FernetCipher(Fernet.generate_key().decode())
    key = f"tenants/{tenant.id}/file"
    EncryptingBackend(raw, cipher).put(key, b"content")
    backend = TenantScopedBackend(EncryptingBackend(MeteredStorageBackend(raw), cipher))

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(operation, "get_control_session", session_scope)
    monkeypatch.setattr(request_lease, "get_control_session", session_scope)
    token = request_lease.open_lease()
    try:
        with tenant_scope(tenant.id):
            for _ in range(reads):
                output = io.BytesIO()
                assert backend.download_to("file", output) == 7
                assert output.getvalue() == b"content"
            if limit is not None:
                with pytest.raises(AdmissionRefused):
                    backend.download_to("file", io.BytesIO())
    finally:
        request_lease.settle_lease(request_lease.detach_lease(token))
    assert _usage(db_session, tenant) == (reads, 0)
    if limit is None:
        assert sorted(row.actual for row in _admissions(db_session, tenant)) == [8, 32]
