"""PostgreSQL physical storage is sampled separately from object storage."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.config import settings
from backend.core.db.owner_operations import analyze_table
from backend.models.tenants.tenants import Tenant
from backend.models.usage.events import UsageEvent
from backend.modules.metering.database_sampler import sample_database_bytes
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def test_sampler_records_exact_deployment_and_attributed_tenant_gauges(
    db_session: Session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "metering_enabled", True)
    first = Tenant(name="Database sample one", slug=f"database-sample-{uuid.uuid4().hex}")
    second = Tenant(name="Database sample two", slug=f"database-sample-{uuid.uuid4().hex}")
    db_session.add_all([first, second])
    db_session.flush()
    table_name = f"tenant_database_sample_{uuid.uuid4().hex}"
    with schema_owner(db_session):
        db_session.execute(
            text(
                f"CREATE TABLE {table_name} "
                "(tenant_id uuid NOT NULL, payload text NOT NULL)"
            )
        )
    db_session.execute(
        text(
            f"INSERT INTO {table_name} (tenant_id, payload) "
            "SELECT :tenant_id, repeat('x', 2048) FROM generate_series(1, :rows)"
        ),
        {"tenant_id": first.id, "rows": 400},
    )
    db_session.execute(
        text(
            f"INSERT INTO {table_name} (tenant_id, payload) "
            "SELECT :tenant_id, repeat('y', 2048) FROM generate_series(1, :rows)"
        ),
        {"tenant_id": second.id, "rows": 100},
    )
    analyze_table(db_session, table_name)

    sample = sample_database_bytes(db_session)

    assert sample is not None
    assert sample.deployment_bytes > 0
    assert sample.tenant_bytes[first.id] > sample.tenant_bytes[second.id] > 0
    rows = db_session.exec(
        select(UsageEvent).where(UsageEvent.metric == "database_bytes")
    ).all()
    assert any(row.tenant_id is None and row.quantity == sample.deployment_bytes for row in rows)
    assert any(
        row.tenant_id == first.id and row.quantity == sample.tenant_bytes[first.id]
        for row in rows
    )
