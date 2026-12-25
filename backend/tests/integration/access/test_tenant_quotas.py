"""Integration tests for per-tenant quota enforcement."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.enterprise.metering.quotas import (
    QuotaExceededError,
    QuotaStatus,
    UnknownPeriodError,
    assert_quota,
    check_quota_status,
)
from backend.models.tenants.quotas import (
    QUOTA_PERIOD_DAILY,
    QUOTA_PERIOD_HOURLY,
    QUOTA_PERIOD_MONTHLY,
    QUOTA_PERIOD_TOTAL,
    TenantQuota,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import (
    METRIC_API_CALLS,
    METRIC_COMPUTE_MS,
    METRIC_STORAGE_BYTES,
    UnknownMetricError,
    record_usage,
)
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _make_tenant(session: Session, *, slug: str) -> Tenant:
    t = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return t


def _make_quota(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    metric: str = METRIC_API_CALLS,
    limit_value: int = 100,
    period: str = QUOTA_PERIOD_MONTHLY,
    enabled: bool = True,
) -> TenantQuota:
    q = TenantQuota(
        tenant_id=tenant_id,
        metric=metric,
        limit_value=limit_value,
        period=period,
        enabled=enabled,
    )
    session.add(q)
    session.commit()
    session.refresh(q)
    return q


class TestCheckQuotaStatus:
    def test_no_quota_returns_none(self, db_session: Session) -> None:
        # Tenant exists but no quota configured → enforcement is a no-op.
        t = _make_tenant(db_session, slug="acme")
        assert (
            check_quota_status(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
            )
            is None
        )

    def test_under_limit_not_exceeded(self, db_session: Session) -> None:
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, limit_value=100)
        # Record 50 api calls
        for _ in range(50):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()

        status = check_quota_status(db_session, tenant_id=t.id, metric=METRIC_API_CALLS)
        assert status is not None
        assert status.used == 50
        assert status.limit == 100
        assert status.remaining == 50
        assert status.exceeded is False

    def test_at_limit_is_exceeded(self, db_session: Session) -> None:
        # Equality counts as exceeded — a quota of 100 refuses
        # the 101st event, not the 102nd. Matches user intent on
        # "no more than 100".
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, limit_value=100)
        for _ in range(100):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()

        status = check_quota_status(db_session, tenant_id=t.id, metric=METRIC_API_CALLS)
        assert status is not None
        assert status.used == 100
        assert status.exceeded is True
        assert status.remaining == 0

    def test_over_limit_remaining_clamped(self, db_session: Session) -> None:
        # remaining is max(0, limit-used); a row that already
        # over-shot doesn't render a negative progress bar.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, limit_value=10)
        for _ in range(15):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        status = check_quota_status(db_session, tenant_id=t.id, metric=METRIC_API_CALLS)
        assert status is not None
        assert status.used == 15
        assert status.exceeded is True
        assert status.remaining == 0

    def test_disabled_quota_reports_not_exceeded_with_zero_used(self, db_session: Session) -> None:
        # Disabled = paused, not deleted. Used is reported as 0 +
        # exceeded=False so dashboards can render "paused" without
        # the usage query firing.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, limit_value=10, enabled=False)
        for _ in range(50):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        status = check_quota_status(db_session, tenant_id=t.id, metric=METRIC_API_CALLS)
        assert status is not None
        assert status.used == 0  # NOT 50 — we skip the usage query when disabled
        assert status.exceeded is False
        assert status.remaining == 10

    def test_cross_tenant_isolation(self, db_session: Session) -> None:
        # Tenant A's quota only sees tenant A's usage.
        a = _make_tenant(db_session, slug="alpha")
        b = _make_tenant(db_session, slug="beta")
        _make_quota(db_session, tenant_id=a.id, limit_value=10)
        # B records 100 api calls — that MUST NOT count toward A's quota.
        for _ in range(100):
            record_usage(
                db_session,
                tenant_id=b.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        status = check_quota_status(db_session, tenant_id=a.id, metric=METRIC_API_CALLS)
        assert status is not None
        assert status.used == 0
        assert status.exceeded is False

    def test_metric_isolation(self, db_session: Session) -> None:
        # Quota on api_calls doesn't count compute_ms usage.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, metric=METRIC_API_CALLS, limit_value=10)
        for _ in range(100):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_COMPUTE_MS,
                quantity=1000,
            )
        db_session.commit()
        status = check_quota_status(db_session, tenant_id=t.id, metric=METRIC_API_CALLS)
        assert status is not None
        assert status.used == 0


class TestPeriodSemantics:
    def test_monthly_resets_on_first_of_month(self, db_session: Session) -> None:
        # An event from last month doesn't count toward this month's quota.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(
            db_session,
            tenant_id=t.id,
            limit_value=10,
            period=QUOTA_PERIOD_MONTHLY,
        )
        # Record 20 api calls 2 months ago — outside the monthly cutoff.
        old_time = (datetime.now(timezone.utc) - timedelta(days=60)).replace(tzinfo=timezone.utc)
        for _ in range(20):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                emitted_at=old_time,
            )
        db_session.commit()
        status = check_quota_status(db_session, tenant_id=t.id, metric=METRIC_API_CALLS)
        assert status is not None
        assert status.used == 0  # Old events don't count

    def test_hourly_period_narrow_window(self, db_session: Session) -> None:
        t = _make_tenant(db_session, slug="acme")
        _make_quota(
            db_session,
            tenant_id=t.id,
            limit_value=5,
            period=QUOTA_PERIOD_HOURLY,
        )
        now = datetime.now(timezone.utc)
        # 3 events in current hour, 3 events 2 hours ago.
        for _ in range(3):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                emitted_at=now,
            )
        for _ in range(3):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
                emitted_at=now - timedelta(hours=2),
            )
        db_session.commit()
        status = check_quota_status(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            period=QUOTA_PERIOD_HOURLY,
            now=now,
        )
        assert status is not None
        assert status.used == 3

    def test_total_period_no_reset(self, db_session: Session) -> None:
        # Total period includes every event ever — old timestamp
        # still counts.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(
            db_session,
            tenant_id=t.id,
            limit_value=100,
            period=QUOTA_PERIOD_TOTAL,
        )
        very_old = datetime(2020, 1, 1, tzinfo=timezone.utc)
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            quantity=42,
            emitted_at=very_old,
        )
        db_session.commit()
        status = check_quota_status(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            period=QUOTA_PERIOD_TOTAL,
        )
        assert status is not None
        assert status.used == 42


class TestGaugeMetrics:
    def test_storage_bytes_uses_latest_not_sum(self, db_session: Session) -> None:
        # GAUGE metric: latest sample wins. The METRIC_KIND field
        # tells the quota layer which read shape to use.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            limit_value=1000,
        )
        # Three samples — the last one is the "current" usage.
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=200,
            emitted_at=datetime.now(timezone.utc) - timedelta(hours=2),
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=500,
            emitted_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        record_usage(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
            quantity=850,
            emitted_at=datetime.now(timezone.utc),
        )
        db_session.commit()
        status = check_quota_status(
            db_session,
            tenant_id=t.id,
            metric=METRIC_STORAGE_BYTES,
        )
        assert status is not None
        # Used is 850 (latest), NOT 1550 (sum of all samples).
        assert status.used == 850
        assert status.exceeded is False


class TestAssertQuota:
    def test_no_op_when_no_quota(self, db_session: Session) -> None:
        t = _make_tenant(db_session, slug="acme")
        # Record some events, no quota exists — assert_quota
        # should be a clean no-op.
        for _ in range(50):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        assert_quota(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
        )  # does not raise

    def test_no_op_when_under_limit(self, db_session: Session) -> None:
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, limit_value=100)
        for _ in range(50):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        assert_quota(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
        )  # does not raise

    def test_raises_at_limit(self, db_session: Session) -> None:
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, limit_value=10)
        for _ in range(10):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        with pytest.raises(QuotaExceededError) as exc_info:
            assert_quota(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
            )
        # Status snapshot carried on the exception so the caller
        # can render a precise error message without a second query.
        status = exc_info.value.status
        assert isinstance(status, QuotaStatus)
        assert status.used == 10
        assert status.limit == 10
        assert status.exceeded is True

    def test_raises_when_disabled_quota_does_not_block(self, db_session: Session) -> None:
        # Paused quota = no enforcement, even if usage way over the cap.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(db_session, tenant_id=t.id, limit_value=10, enabled=False)
        for _ in range(100):
            record_usage(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                quantity=1,
            )
        db_session.commit()
        # Does not raise.
        assert_quota(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
        )


class TestValidation:
    def test_unknown_metric_raises(self, db_session: Session) -> None:
        t = _make_tenant(db_session, slug="acme")
        with pytest.raises(UnknownMetricError):
            check_quota_status(
                db_session,
                tenant_id=t.id,
                metric="bogus_metric",
            )

    def test_unknown_period_raises(self, db_session: Session) -> None:
        t = _make_tenant(db_session, slug="acme")
        with pytest.raises(UnknownPeriodError):
            check_quota_status(
                db_session,
                tenant_id=t.id,
                metric=METRIC_API_CALLS,
                period="weekly",
            )

    def test_db_check_constraint_rejects_zero_limit(self, db_session: Session) -> None:
        # Schema-level CHECK rejects limit_value <= 0 even if
        # the API layer was bypassed.
        from sqlalchemy.exc import IntegrityError

        t = _make_tenant(db_session, slug="acme")
        bad = TenantQuota(
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            limit_value=0,
            period=QUOTA_PERIOD_MONTHLY,
        )
        db_session.add(bad)
        with pytest.raises(IntegrityError):
            db_session.flush()


class TestMigrationModelDriftGuard:
    def test_migration_check_constraint_matches_canonical_metrics(self) -> None:
        # The latest metric-set migration owns the concrete list used by the
        # database CHECK constraints. The model's
        # CheckConstraint is derived dynamically from
        # USAGE_METRIC_NAMES. If a later change adds a metric to
        # USAGE_METRIC_NAMES without an accompanying migration,
        # the model + DB constraint would silently drift: ORM-
        # validated rows would fail at the DB layer.
        #
        # Pin the two together at CI time so drift surfaces as a
        # failing test, not as a runtime IntegrityError on first
        # write of the new metric.
        import runpy
        from pathlib import Path

        from backend.models.usage.events import USAGE_METRIC_NAMES

        migration_path = (
            Path(__file__).resolve().parents[4]
            / "backend"
            / "migrations"
            / "versions"
            / "0569_tenant_database_storage_meter.py"
        )
        migration = runpy.run_path(str(migration_path))
        assert tuple(migration["_NEW_METRICS"]) == tuple(USAGE_METRIC_NAMES)


class TestUniqueConstraint:
    def test_duplicate_scope_rejected_at_db(self, db_session: Session) -> None:
        # (tenant_id, metric, period) is unique — two competing
        # quotas for the same scope are a misconfiguration.
        from sqlalchemy.exc import IntegrityError

        t = _make_tenant(db_session, slug="acme")
        _make_quota(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            period=QUOTA_PERIOD_MONTHLY,
            limit_value=100,
        )
        dup = TenantQuota(
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            limit_value=200,
            period=QUOTA_PERIOD_MONTHLY,
        )
        db_session.add(dup)
        with pytest.raises(IntegrityError):
            db_session.flush()

    def test_distinct_period_allowed(self, db_session: Session) -> None:
        # Same (tenant, metric) with different period is allowed
        # — operator can layer a daily floor under a monthly cap.
        t = _make_tenant(db_session, slug="acme")
        _make_quota(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            period=QUOTA_PERIOD_MONTHLY,
            limit_value=10000,
        )
        # Daily quota: 500 — different scope row, accepted.
        _make_quota(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            period=QUOTA_PERIOD_DAILY,
            limit_value=500,
        )
        # Both should be queryable independently.
        monthly = check_quota_status(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            period=QUOTA_PERIOD_MONTHLY,
        )
        daily = check_quota_status(
            db_session,
            tenant_id=t.id,
            metric=METRIC_API_CALLS,
            period=QUOTA_PERIOD_DAILY,
        )
        assert monthly is not None
        assert daily is not None
        assert monthly.limit == 10000
        assert daily.limit == 500
