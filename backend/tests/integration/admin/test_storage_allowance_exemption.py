"""An organization's export of its own data passes its storage allowance, never the deployment cap.

``tenant_allowance_exempt`` lets an organization that has filled its storage
still take its data out. These tests pin the three halves of that promise: the
organization's allowance stops refusing the write, the deployment's capacity
still refuses it, and the write still moves the organization's gauge so the
later delete balances it.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage.allowance_exemption import tenant_allowance_exempt
from backend.modules.object_storage.capacity import storage_capacity
from backend.modules.object_storage.quota import StorageQuotaExceededError
from backend.tests.integration.admin.test_storage_capacity_gauge import (
    LIMIT,
    Listing,
    _admit,
    _gauge_rows,
    _seed_gauge,
    control,  # noqa: F401 - fixture used by ``tenant``
    tenant,  # noqa: F401 - fixture
)

pytestmark = pytest.mark.integration


def test_a_full_organization_is_still_refused_outside_the_exemption(
    db_session: Session,
    tenant: uuid.UUID,  # noqa: F811
) -> None:
    _seed_gauge(db_session, tenant, LIMIT)

    with pytest.raises(StorageQuotaExceededError):
        _admit(tenant, Listing(LIMIT), incoming_bytes=1)


def test_the_exemption_admits_past_the_allowance_and_moves_the_gauge(
    db_session: Session,
    tenant: uuid.UUID,  # noqa: F811
) -> None:
    _seed_gauge(db_session, tenant, LIMIT)
    listing = Listing(LIMIT)

    with tenant_allowance_exempt():
        _admit(tenant, listing, incoming_bytes=250)

    assert listing.calls == 0
    latest = _gauge_rows(db_session, tenant)[-1]
    assert latest.quantity == LIMIT + 250
    assert latest.details is not None
    assert latest.details["delta_bytes"] == 250


def test_the_exemption_ends_with_its_block(
    db_session: Session,
    tenant: uuid.UUID,  # noqa: F811
) -> None:
    _seed_gauge(db_session, tenant, LIMIT)

    with tenant_allowance_exempt():
        _admit(tenant, Listing(LIMIT), incoming_bytes=1)
    with pytest.raises(StorageQuotaExceededError):
        _admit(tenant, Listing(LIMIT), incoming_bytes=1)


def test_the_exemption_never_passes_the_deployment_cap(
    db_session: Session,
    tenant: uuid.UUID,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metering_enabled", True)
    _seed_gauge(db_session, tenant, LIMIT)
    _seed_gauge(db_session, None, 9_000)

    with pytest.raises(StorageQuotaExceededError):
        with (
            tenant_allowance_exempt(),
            tenant_scope(tenant),
            storage_capacity(
                tenant_id=tenant,
                usage=Listing(LIMIT),
                tenant_usage_complete=True,
                incoming_bytes=1_001,
                deployment_max_bytes=10_000,
            ),
        ):
            pass
    assert [row.quantity for row in _gauge_rows(db_session, tenant)] == [LIMIT]
    assert [row.quantity for row in _gauge_rows(db_session, None)][-1] == 9_000
