"""Storage admission reads a gauge and applies deltas instead of listing per write."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta

import pytest
from sqlalchemy import delete, text
from sqlmodel import Session, col, select

from backend.config import Settings, settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import UsageEvent
from backend.modules.object_storage import capacity
from backend.modules.object_storage.base import StorageUsage
from backend.modules.object_storage.capacity import (
    latest_storage_gauge,
    record_storage_sample,
    storage_capacity,
    storage_listing_started,
    storage_release,
)
from backend.modules.object_storage.quota import (
    FreeStorageLimitReached,
    StorageQuotaExceededError,
)

pytestmark = pytest.mark.integration

LIMIT = 1_000


class Listing:
    """A scope listing that counts how often admission falls back to it."""

    def __init__(self, total_bytes: int, *, object_count: int = 3, truncated: bool = False):
        self.result = StorageUsage(
            backend_type="test",
            total_bytes=total_bytes,
            object_count=object_count,
            truncated=truncated,
        )
        self.calls = 0

    def __call__(self, _scope: uuid.UUID | None) -> StorageUsage:
        self.calls += 1
        return self.result


@pytest.fixture
def control(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> Callable[[], Session]:
    connection = db_session.get_bind()

    def factory() -> Session:
        return Session(bind=connection, join_transaction_mode="create_savepoint")

    monkeypatch.setattr(capacity, "get_control_session", factory)
    return factory


@pytest.fixture
def tenant(db_session: Session, control: Callable[[], Session]) -> uuid.UUID:
    row = Tenant(
        name="Gauge tenant",
        slug=f"gauge-{uuid.uuid4().hex[:12]}",
        settings_json={"resources": {"allowances": [{"metric": "storage_bytes", "limit": LIMIT}]}},
    )
    db_session.add(row)
    db_session.commit()
    return row.id


def _gauge_rows(session: Session, scope: uuid.UUID | None) -> list[UsageEvent]:
    column = col(UsageEvent.tenant_id)
    with tenant_scope(scope):
        return list(
            session.exec(
                select(UsageEvent)
                .where(
                    UsageEvent.metric == "storage_bytes",
                    column.is_(None) if scope is None else column == scope,
                )
                .order_by(col(UsageEvent.emitted_at))
            )
        )


def _seed_gauge(
    session: Session,
    scope: uuid.UUID | None,
    total_bytes: int,
    *,
    object_count: int = 3,
    age: timedelta = timedelta(0),
) -> None:
    with tenant_scope(scope):
        now = session.execute(text("SELECT clock_timestamp()")).scalar_one()
        session.add(
            UsageEvent(
                tenant_id=scope,
                metric="storage_bytes",
                quantity=total_bytes,
                emitted_at=now - age,
                details={"source": "tenant_sample", "object_count": object_count},
            )
        )
        session.commit()


def _admit(scope: uuid.UUID, listing: Listing, **kwargs) -> None:
    with (
        tenant_scope(scope),
        storage_capacity(tenant_id=scope, usage=listing, tenant_usage_complete=True, **kwargs),
    ):
        pass


def test_a_full_free_workspace_is_told_it_can_upgrade(db_session: Session, control) -> None:
    row = Tenant(
        name="Free gauge tenant",
        slug=f"free-gauge-{uuid.uuid4().hex[:12]}",
        settings_json={
            "resources": {
                "free": True,
                "allowances": [{"metric": "storage_bytes", "limit": LIMIT}],
            }
        },
    )
    db_session.add(row)
    db_session.commit()
    _seed_gauge(db_session, row.id, LIMIT)

    with pytest.raises(FreeStorageLimitReached, match="Upgrade"):
        _admit(row.id, Listing(LIMIT), incoming_bytes=1)


def test_fresh_gauge_admits_without_listing_and_records_the_delta(
    db_session: Session, tenant: uuid.UUID
) -> None:
    _seed_gauge(db_session, tenant, 900)
    listing = Listing(900)

    _admit(tenant, listing, incoming_bytes=100)

    assert listing.calls == 0
    latest = _gauge_rows(db_session, tenant)[-1]
    assert latest.quantity == 1_000
    assert latest.details is not None
    assert latest.details["source"] == "storage_write"
    assert latest.details["object_count"] == 4
    assert latest.details["delta_bytes"] == 100
    assert latest.details["delta_objects"] == 1

    with pytest.raises(StorageQuotaExceededError, match="capacity exceeded"):
        _admit(tenant, listing, incoming_bytes=1)
    assert listing.calls == 0


def test_overwrite_counts_only_the_size_difference(db_session: Session, tenant: uuid.UUID) -> None:
    _seed_gauge(db_session, tenant, 950)
    listing = Listing(950)

    # 950 - 400 + 420 = 970 fits even though 950 + 420 would not.
    _admit(tenant, listing, incoming_bytes=420, existing_bytes=lambda: 400)

    latest = _gauge_rows(db_session, tenant)[-1]
    assert latest.quantity == 970
    assert latest.details is not None
    assert latest.details["object_count"] == 3
    assert latest.details["delta_bytes"] == 20
    assert listing.calls == 0


def test_missing_gauge_is_seeded_by_one_listing(db_session: Session, tenant: uuid.UUID) -> None:
    listing = Listing(200, object_count=7)

    _admit(tenant, listing, incoming_bytes=50)
    _admit(tenant, listing, incoming_bytes=50)

    assert listing.calls == 1
    rows = _gauge_rows(db_session, tenant)
    assert [row.details["source"] for row in rows if row.details] == [
        "storage_reconcile",
        "storage_write",
        "storage_write",
    ]
    assert [row.quantity for row in rows] == [200, 250, 300]
    assert rows[-1].details is not None
    assert rows[-1].details["object_count"] == 9


def test_stale_gauge_is_reconciled_once(db_session: Session, tenant: uuid.UUID) -> None:
    _seed_gauge(db_session, tenant, 10, age=capacity.gauge_max_age() + timedelta(minutes=1))
    listing = Listing(600)

    _admit(tenant, listing, incoming_bytes=100)
    _admit(tenant, listing, incoming_bytes=100)

    assert listing.calls == 1
    assert _gauge_rows(db_session, tenant)[-1].quantity == 800


def test_refused_write_keeps_the_listing_it_paid_for(
    db_session: Session, tenant: uuid.UUID
) -> None:
    listing = Listing(LIMIT)

    for _ in range(2):
        with pytest.raises(StorageQuotaExceededError, match="capacity exceeded"):
            _admit(tenant, listing, incoming_bytes=1)

    assert listing.calls == 1
    assert [row.quantity for row in _gauge_rows(db_session, tenant)] == [LIMIT]


def test_incomplete_listing_refuses_and_records_nothing(
    db_session: Session, tenant: uuid.UUID
) -> None:
    listing = Listing(0, truncated=True)

    with pytest.raises(StorageQuotaExceededError, match="incomplete"):
        _admit(tenant, listing, incoming_bytes=1)

    assert _gauge_rows(db_session, tenant) == []


def test_admitted_stream_records_its_final_size(db_session: Session, tenant: uuid.UUID) -> None:
    _seed_gauge(db_session, tenant, 990)
    listing = Listing(990)

    # Remaining capacity admits a stream whose final size exceeds it.
    _admit(tenant, listing, written_bytes=lambda: 500)

    assert _gauge_rows(db_session, tenant)[-1].quantity == 1_490
    with pytest.raises(StorageQuotaExceededError):
        _admit(tenant, listing, written_bytes=lambda: 1)
    assert listing.calls == 0


def test_unmeasurable_stream_forces_a_listing_before_the_next_write(
    db_session: Session, tenant: uuid.UUID
) -> None:
    _seed_gauge(db_session, tenant, 100)
    listing = Listing(400)

    def unavailable() -> int:
        raise OSError("size unavailable")

    _admit(tenant, listing, written_bytes=unavailable)
    assert listing.calls == 0
    _admit(tenant, listing, incoming_bytes=10)

    assert listing.calls == 1
    assert _gauge_rows(db_session, tenant)[-1].quantity == 410


def test_failed_write_leaves_the_gauge_unchanged(db_session: Session, tenant: uuid.UUID) -> None:
    _seed_gauge(db_session, tenant, 100)

    with pytest.raises(RuntimeError, match="provider down"):
        with (
            tenant_scope(tenant),
            storage_capacity(
                tenant_id=tenant, usage=Listing(100), tenant_usage_complete=True, incoming_bytes=10
            ),
        ):
            raise RuntimeError("provider down")

    assert [row.quantity for row in _gauge_rows(db_session, tenant)] == [100]


def test_delete_frees_its_bytes_once(db_session: Session, tenant: uuid.UUID) -> None:
    _seed_gauge(db_session, tenant, LIMIT, object_count=5)
    sizes: list[int | None] = [300, None]

    for size in sizes:
        with (
            tenant_scope(tenant),
            storage_release(
                tenant_id=tenant, tenant_usage_complete=True, stored_bytes=lambda: size
            ),
        ):
            pass

    rows = _gauge_rows(db_session, tenant)
    assert [row.quantity for row in rows] == [LIMIT, 700]
    assert rows[-1].details is not None
    assert rows[-1].details["object_count"] == 4
    assert rows[-1].details["delta_bytes"] == -300
    _admit(tenant, Listing(LIMIT), incoming_bytes=300)


def test_sampler_adds_back_growth_recorded_during_its_listing(
    db_session: Session, tenant: uuid.UUID, control: Callable[[], Session]
) -> None:
    _seed_gauge(db_session, tenant, 100)
    with control() as session:
        listed_at = storage_listing_started(session)
        session.commit()
    # Admitted while the sampler listed: the listing may not have seen either.
    _admit(tenant, Listing(100), incoming_bytes=50)
    with (
        tenant_scope(tenant),
        storage_release(tenant_id=tenant, tenant_usage_complete=True, stored_bytes=lambda: 20),
    ):
        pass

    with control() as session:
        recorded = record_storage_sample(
            session,
            scope=tenant,
            usage=StorageUsage(backend_type="test", total_bytes=100, object_count=3),
            listed_at=listed_at,
            source="tenant_sample",
        )
        session.commit()
        gauge = latest_storage_gauge(session, tenant)

    # Growth is added back; the shrink is not (refuse early, never late).
    assert recorded == 150
    assert gauge is not None
    assert gauge.total_bytes == 150
    assert gauge.object_count == 4
    assert gauge.reconciled_at == listed_at


def test_deployment_gauge_stays_untenanted_inside_a_tenant_request(
    db_session: Session, tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "metering_enabled", True)
    _seed_gauge(db_session, tenant, 0)
    _seed_gauge(db_session, None, 5_000)
    listing = Listing(0)

    for _ in range(2):
        with (
            tenant_scope(tenant),
            storage_capacity(
                tenant_id=tenant,
                usage=listing,
                tenant_usage_complete=True,
                incoming_bytes=10,
                deployment_max_bytes=10_000,
            ),
        ):
            pass

    assert listing.calls == 0
    deployment = _gauge_rows(db_session, None)[-3:]
    assert [row.quantity for row in deployment] == [5_000, 5_010, 5_020]
    assert all(row.tenant_id is None for row in deployment)
    assert [row.quantity for row in _gauge_rows(db_session, tenant)] == [0, 10, 20]
    with pytest.raises(StorageQuotaExceededError):
        with (
            tenant_scope(tenant),
            storage_capacity(
                tenant_id=tenant,
                usage=listing,
                tenant_usage_complete=True,
                incoming_bytes=4_981,
                deployment_max_bytes=10_000,
            ),
        ):
            pass


def test_concurrent_writers_cannot_exceed_the_cap(engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two writers that each fit alone: the lock admits exactly one."""
    monkeypatch.setattr(capacity, "get_control_session", lambda: Session(engine))
    with Session(engine) as session:
        row = Tenant(
            name="Gauge race",
            slug=f"gauge-race-{uuid.uuid4().hex[:12]}",
            settings_json={
                "resources": {"allowances": [{"metric": "storage_bytes", "limit": LIMIT}]}
            },
        )
        session.add(row)
        session.commit()
        tenant_id = row.id
    try:
        with Session(engine) as session:
            _seed_gauge(session, tenant_id, 400)
        first_admitted = threading.Event()
        outcomes: list[str] = []

        def writer(hold: bool) -> None:
            try:
                with (
                    tenant_scope(tenant_id),
                    storage_capacity(
                        tenant_id=tenant_id,
                        usage=Listing(400),
                        tenant_usage_complete=True,
                        incoming_bytes=500,
                    ),
                ):
                    first_admitted.set()
                    if hold:
                        # The second writer must wait here, then see 900.
                        threading.Event().wait(0.5)
                outcomes.append("admitted")
            except StorageQuotaExceededError:
                outcomes.append("refused")

        first = threading.Thread(target=writer, args=(True,))
        first.start()
        assert first_admitted.wait(10)
        second = threading.Thread(target=writer, args=(False,))
        second.start()
        first.join(10)
        second.join(10)

        assert sorted(outcomes) == ["admitted", "refused"]
        with Session(engine) as session:
            gauge = latest_storage_gauge(session, tenant_id)
        assert gauge is not None
        assert gauge.total_bytes == 900
    finally:
        with Session(engine) as session, tenant_scope(tenant_id):
            session.execute(delete(UsageEvent).where(col(UsageEvent.tenant_id) == tenant_id))
            session.execute(delete(Tenant).where(col(Tenant.id) == tenant_id))
            session.commit()


@pytest.fixture
def local_storage(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    from backend.modules.object_storage import usage as usage_module

    monkeypatch.setattr(usage_module.settings, "iceberg_warehouse_prefix", "iceberg")
    yield Settings(
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path),
        object_storage_tenant_scoped=True,
        iceberg_warehouse_prefix="iceberg",
    )


def test_object_writes_list_once_then_move_the_gauge(
    db_session: Session,
    tenant: uuid.UUID,
    local_storage: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.metering import operation
    from backend.modules.object_storage import usage as usage_module
    from backend.modules.object_storage.factory import get_object_storage

    monkeypatch.setattr(operation, "get_control_session", capacity.get_control_session)
    listings = 0
    real_listing = usage_module.tenant_storage_usage

    def counted(backend, tenant_id, *, complete=False):
        nonlocal listings
        listings += 1
        assert complete is True
        return real_listing(backend, tenant_id, complete=complete)

    monkeypatch.setattr(usage_module, "tenant_storage_usage", counted)
    store = get_object_storage(local_storage)
    with tenant_scope(tenant):
        store.put("a.bin", b"x" * 300)
        store.put("b.bin", b"x" * 300)
        store.put("a.bin", b"x" * 100)
        with pytest.raises(StorageQuotaExceededError):
            store.put("c.bin", b"x" * 700)
        store.delete("b.bin")
        store.delete("b.bin")
        store.put("c.bin", b"x" * 700)
        # The admission path never listed again after seeding the gauge.
        assert listings == 1
        physical = real_listing(store.inner.inner, tenant)  # type: ignore[attr-defined]

    gauge = latest_storage_gauge(db_session, tenant)
    assert gauge is not None
    assert gauge.total_bytes == physical.total_bytes
    assert gauge.object_count == physical.object_count == 2


def test_incomplete_deployment_listing_still_samples_tenants(
    db_session: Session, tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from backend.modules.metering.storage_sampler import sample_storage_bytes

    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    backend = MagicMock()
    # Production: the whole container exceeds one walk, every tenant fits.
    backend.usage.return_value = StorageUsage(
        backend_type="azure", total_bytes=0, object_count=0, truncated=True
    )
    backend.usage_for_prefix.return_value = StorageUsage(
        backend_type="azure", total_bytes=321, object_count=4
    )

    assert sample_storage_bytes(db_session, backend=backend) is None

    rows = _gauge_rows(db_session, tenant)
    assert [row.quantity for row in rows] == [321]
    assert rows[0].details is not None
    assert rows[0].details["source"] == "tenant_sample"
    assert rows[0].details["object_count"] == 4


def test_sample_over_an_unmeasured_write_still_forces_a_listing(
    db_session: Session, tenant: uuid.UUID, control: Callable[[], Session]
) -> None:
    _seed_gauge(db_session, tenant, 100)
    with control() as session:
        listed_at = storage_listing_started(session)
        session.commit()

    def unavailable() -> int:
        raise OSError("size unavailable")

    _admit(tenant, Listing(100), written_bytes=unavailable)
    with control() as session:
        record_storage_sample(
            session,
            scope=tenant,
            usage=StorageUsage(backend_type="test", total_bytes=100, object_count=3),
            listed_at=listed_at,
            source="tenant_sample",
        )
        session.commit()

    listing = Listing(700)
    _admit(tenant, listing, incoming_bytes=10)
    assert listing.calls == 1
    assert _gauge_rows(db_session, tenant)[-1].quantity == 710


def _capped_azure(monkeypatch: pytest.MonkeyPatch, cap: int):
    """A real Azure listing over an in-memory container with a small display cap."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch

    import backend.modules.object_storage.azure as azure_module
    from backend.modules.object_storage.base import ObjectNotFoundError, StoredObject

    monkeypatch.setattr(azure_module, "_USAGE_MAX_OBJECTS", cap)
    blobs: dict[str, int] = {}

    class InMemoryAzure(azure_module.AzureBlobBackend):
        def put(self, key, data, *, content_type=None):
            payload = data if isinstance(data, bytes) else data.read()
            blobs[key] = len(payload)
            return StoredObject(key=key, size=len(payload), content_type=content_type)

        def stored_size(self, key):
            if key not in blobs:
                raise ObjectNotFoundError(key)
            return blobs[key]

    service = MagicMock()
    service.url = "https://lodgetest.blob.core.windows.net"
    container = service.get_container_client.return_value
    container.list_blobs.side_effect = lambda name_starts_with="": iter(
        [
            SimpleNamespace(name=name, size=size)
            for name, size in sorted(blobs.items())
            if name.startswith(name_starts_with)
        ]
    )
    with (
        patch("azure.identity.DefaultAzureCredential"),
        patch("azure.storage.blob.BlobServiceClient", return_value=service),
    ):
        backend = InMemoryAzure(
            account_url="https://lodgetest.blob.core.windows.net", container="objects"
        )
    return backend, blobs


def test_authoritative_listings_count_past_the_display_cap(
    db_session: Session, tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.metering.storage_sampler import sample_storage_bytes
    from backend.modules.object_storage.quota import ResourceStorageQuotaBackend
    from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

    azure, blobs = _capped_azure(monkeypatch, cap=3)
    for index in range(7):
        blobs[f"tenants/{tenant}/existing-{index}"] = 10
    store = TenantScopedBackend(ResourceStorageQuotaBackend(azure, tenant_scoped=True))

    with tenant_scope(tenant):
        # No gauge yet: admission seeds it from a complete listing. A capped
        # listing would have refused this write as incomplete.
        store.put("new", b"x" * 5)
        display = store.usage_for_prefix("")
    gauge = latest_storage_gauge(db_session, tenant)
    assert gauge is not None
    assert (gauge.total_bytes, gauge.object_count) == (75, 8)
    assert (display.object_count, display.truncated) == (3, True)

    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "object_storage_tenant_scoped", True)
    sample_storage_bytes(db_session, backend=store)
    rows = _gauge_rows(db_session, tenant)
    assert rows[-1].details is not None
    assert rows[-1].details["source"] == "tenant_sample"
    assert (rows[-1].quantity, rows[-1].details["object_count"]) == (75, 8)
    deployment = _gauge_rows(db_session, None)[-1]
    assert deployment.details is not None
    assert deployment.details["source"] == "deployment_sample"
    assert deployment.quantity == sum(blobs.values())
