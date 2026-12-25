"""Tests for the asset_health model + record_health helper."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.assets.health import AssetHealth
from backend.modules.assets import AssetKind
from backend.modules.health import (
    get_asset_health,
    health_by_metric,
    record_health,
)

pytestmark = pytest.mark.unit


class TestRecordHealth:
    def test_inserts_new_row(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        row = record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 42},
        )
        db_session.commit()
        assert row.metric_name == "row_count"
        assert row.value == {"rows": 42}

        stored = db_session.scalars(
            select(AssetHealth).where(AssetHealth.asset_id == asset_id)
        ).one()
        assert stored.value == {"rows": 42}

    def test_upsert_overwrites_on_same_key(self, db_session: Session) -> None:
        """Re-emitting the same (tenant, asset, metric) triple must
        overwrite the previous reading — the table is a latest-value
        snapshot, not an event log."""
        asset_id = uuid.uuid4()
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 10},
        )
        db_session.commit()
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 20},
        )
        db_session.commit()

        rows = list(
            db_session.scalars(select(AssetHealth).where(AssetHealth.asset_id == asset_id)).all()
        )
        assert len(rows) == 1
        assert rows[0].value == {"rows": 20}

    def test_different_metrics_coexist(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 10},
        )
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="error_rate",
            value={"pct": 0.05},
        )
        db_session.commit()

        rows = list(
            db_session.scalars(select(AssetHealth).where(AssetHealth.asset_id == asset_id)).all()
        )
        assert len(rows) == 2

    def test_computed_at_accepts_explicit_timestamp(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        t = datetime.now(timezone.utc) - timedelta(days=7)
        row = record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 1},
            computed_at=t,
        )
        db_session.commit()
        # datetime round-trip through Postgres can round microseconds
        # AND drop the timezone on some drivers — coerce to UTC-aware
        # before comparing so the diff is purely about the stored value.
        stored = row.computed_at
        if stored.tzinfo is None:
            stored = stored.replace(tzinfo=timezone.utc)
        assert abs((stored - t).total_seconds()) < 1

    def test_tenant_scoped_upsert(self, db_session: Session) -> None:
        """Two tenants writing the same (asset, metric) must each
        keep their own row — the dedup key includes tenant_id."""
        asset_id = uuid.uuid4()
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()

        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 1},
            tenant_id=tenant_a,
        )
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 2},
            tenant_id=tenant_b,
        )
        db_session.commit()

        rows = list(
            db_session.scalars(select(AssetHealth).where(AssetHealth.asset_id == asset_id)).all()
        )
        assert len(rows) == 2
        by_tenant = {r.tenant_id: r.value for r in rows}
        assert by_tenant[tenant_a] == {"rows": 1}
        assert by_tenant[tenant_b] == {"rows": 2}


class TestGetAssetHealth:
    def test_returns_every_metric_for_one_asset(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 10},
        )
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="error_rate",
            value={"pct": 0.1},
        )
        db_session.commit()

        rows = get_asset_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
        )
        metrics = {r.metric_name for r in rows}
        assert metrics == {"row_count", "error_rate"}

    def test_tenant_scope_prevents_leakage(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        tenant_a = uuid.uuid4()
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            metric_name="row_count",
            value={"rows": 1},
            tenant_id=tenant_a,
        )
        db_session.commit()

        # Pre-tenant-scoping null caller must NOT see tenant-A's row.
        null_rows = get_asset_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            tenant_id=None,
        )
        assert null_rows == []
        # Tenant A sees its own row.
        a_rows = get_asset_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=asset_id,
            tenant_id=tenant_a,
        )
        assert len(a_rows) == 1


class TestHealthByMetric:
    def test_returns_every_asset_with_a_metric(self, db_session: Session) -> None:
        a = uuid.uuid4()
        b = uuid.uuid4()
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=a,
            metric_name="row_count",
            value={"rows": 1},
        )
        record_health(
            db_session,
            asset_kind=AssetKind.ENTITY,
            asset_id=b,
            metric_name="row_count",
            value={"rows": 2},
        )
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=a,
            metric_name="error_rate",
            value={"pct": 0.1},
        )
        db_session.commit()

        rows = health_by_metric(db_session, metric_name="row_count")
        assert len(rows) == 2
        kinds_ids = {(r.asset_kind, r.asset_id) for r in rows}
        assert kinds_ids == {("document", a), ("entity", b)}
