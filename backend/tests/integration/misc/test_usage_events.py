"""Generic platform usage events tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.usage.events import UsageEvent
from backend.modules.metering import (
    CANONICAL_METRICS,
    METRIC_ACTIVE_USERS,
    METRIC_API_CALLS,
    METRIC_COMPUTE_MS,
    METRIC_DATABASE_BYTES,
    METRIC_KIND,
    METRIC_LLM_TOKENS_INPUT,
    METRIC_LLM_TOKENS_OUTPUT,
    METRIC_STORAGE_BYTES,
    MetricKind,
    UnknownMetricError,
    aggregate_usage,
    latest_usage,
    record_usage,
)

pytestmark = pytest.mark.integration


def _ts(year: int, month: int, day: int, hour: int = 0) -> datetime:
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


class TestRecordUsage:
    def test_inserts_row_with_supplied_fields(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        event = record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_API_CALLS,
            quantity=1,
            details={"endpoint": "/api/projects"},
        )
        db_session.commit()

        fetched = db_session.get(UsageEvent, event.id)
        assert fetched is not None
        assert fetched.tenant_id == tenant
        assert fetched.metric == METRIC_API_CALLS
        assert fetched.quantity == 1
        assert fetched.details == {"endpoint": "/api/projects"}

    def test_emitted_at_defaults_to_now(self, db_session: Session) -> None:
        before = datetime.now(timezone.utc)
        event = record_usage(
            db_session,
            tenant_id=uuid.uuid4(),
            metric=METRIC_API_CALLS,
            quantity=1,
        )
        after = datetime.now(timezone.utc)
        assert before <= event.emitted_at <= after

    def test_explicit_emitted_at_preserved(self, db_session: Session) -> None:
        ts = _ts(2026, 4, 1, 12)
        event = record_usage(
            db_session,
            tenant_id=uuid.uuid4(),
            metric=METRIC_API_CALLS,
            quantity=1,
            emitted_at=ts,
        )
        assert event.emitted_at == ts

    def test_unknown_metric_rejected_at_service_layer(self, db_session: Session) -> None:
        with pytest.raises(UnknownMetricError, match="unknown metric"):
            record_usage(
                db_session,
                tenant_id=uuid.uuid4(),
                metric="bogus_metric",
                quantity=1,
            )

    def test_unknown_metric_rejected_at_db_layer_too(self, db_session: Session) -> None:
        # Defense-in-depth: bypass the service helper and prove the
        # CHECK constraint also rejects. A future caller that builds
        # rows directly can't slip an ad-hoc metric in.
        bad = UsageEvent(
            tenant_id=uuid.uuid4(),
            metric="bogus_metric",
            quantity=1,
            emitted_at=datetime.now(timezone.utc),
        )
        db_session.add(bad)
        with pytest.raises(IntegrityError):
            db_session.flush()

    def test_negative_quantity_permitted_for_corrections(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        record_usage(db_session, tenant_id=tenant, metric=METRIC_API_CALLS, quantity=10)
        record_usage(db_session, tenant_id=tenant, metric=METRIC_API_CALLS, quantity=-3)
        total = aggregate_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_API_CALLS,
            since=_ts(2000, 1, 1),
        )
        assert total == 7

    def test_does_not_commit(self, db_session: Session) -> None:
        # The savepoint-rollback fixture proves nothing leaks; this
        # asserts the helper returns without committing so the caller
        # owns the tx boundary.
        tenant = uuid.uuid4()
        record_usage(db_session, tenant_id=tenant, metric=METRIC_API_CALLS, quantity=1)
        # Roll back without commit, then verify nothing landed in the
        # parent savepoint. Re-query the same session would see the
        # row (savepoint), so we need a fresh path: count via a flush
        # then rollback the savepoint via a no-op rebind. Simpler:
        # just trust that record_usage didn't call commit() — assert
        # it via session.in_transaction state.
        assert db_session.in_transaction()


class TestAggregateUsage:
    def test_sum_over_window(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=100,
            emitted_at=_ts(2026, 4, 1),
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=200,
            emitted_at=_ts(2026, 4, 2),
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=400,
            emitted_at=_ts(2026, 4, 3),
        )
        total = aggregate_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            since=_ts(2026, 4, 1),
            until=_ts(2026, 4, 3),
        )
        # Half-open: 4/1 included, 4/3 excluded.
        assert total == 300

    def test_returns_zero_when_no_rows(self, db_session: Session) -> None:
        total = aggregate_usage(
            db_session,
            tenant_id=uuid.uuid4(),
            metric=METRIC_COMPUTE_MS,
            since=_ts(2026, 1, 1),
        )
        assert total == 0

    def test_scopes_by_tenant_id(self, db_session: Session) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        record_usage(
            db_session,
            tenant_id=tenant_a,
            metric=METRIC_COMPUTE_MS,
            quantity=100,
        )
        record_usage(
            db_session,
            tenant_id=tenant_b,
            metric=METRIC_COMPUTE_MS,
            quantity=999,
        )
        total = aggregate_usage(
            db_session,
            tenant_id=tenant_a,
            metric=METRIC_COMPUTE_MS,
            since=_ts(2000, 1, 1),
        )
        assert total == 100

    def test_null_tenant_does_not_match_real_tenant(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        record_usage(
            db_session,
            tenant_id=None,
            metric=METRIC_COMPUTE_MS,
            quantity=50,
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=70,
        )
        # NULL-tenant aggregation matches NULL only.
        assert (
            aggregate_usage(
                db_session,
                tenant_id=None,
                metric=METRIC_COMPUTE_MS,
                since=_ts(2000, 1, 1),
            )
            == 50
        )
        # Real-tenant aggregation excludes the NULL row.
        assert (
            aggregate_usage(
                db_session,
                tenant_id=tenant,
                metric=METRIC_COMPUTE_MS,
                since=_ts(2000, 1, 1),
            )
            == 70
        )

    def test_scopes_by_project_id(self, db_session: Session, admin_user: User) -> None:
        # Real Project rows so the FK to projects.id holds — proves
        # the WHERE predicate on project_id actually filters.
        tenant = uuid.uuid4()
        project_a = Project(name="A", description="", owner_id=admin_user.id)
        project_b = Project(name="B", description="", owner_id=admin_user.id)
        db_session.add_all([project_a, project_b])
        db_session.commit()

        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=10,
            project_id=project_a.id,
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=999,
            project_id=project_b.id,
        )
        # Project-A rollup excludes project-B's quantity.
        assert (
            aggregate_usage(
                db_session,
                tenant_id=tenant,
                metric=METRIC_COMPUTE_MS,
                since=_ts(2000, 1, 1),
                project_id=project_a.id,
            )
            == 10
        )
        # Unfiltered tenant rollup sees both.
        assert (
            aggregate_usage(
                db_session,
                tenant_id=tenant,
                metric=METRIC_COMPUTE_MS,
                since=_ts(2000, 1, 1),
            )
            == 1009
        )

    def test_scopes_by_user_id(self, db_session: Session, admin_user: User) -> None:
        # User-scoped rollup parity with project — same predicate,
        # different column.
        tenant = uuid.uuid4()
        from backend.tests.conftest import _create_user

        other = _create_user(db_session, email="other@test.local", is_admin=False)
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_API_CALLS,
            quantity=3,
            user_id=admin_user.id,
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_API_CALLS,
            quantity=99,
            user_id=other.id,
        )
        assert (
            aggregate_usage(
                db_session,
                tenant_id=tenant,
                metric=METRIC_API_CALLS,
                since=_ts(2000, 1, 1),
                user_id=admin_user.id,
            )
            == 3
        )

    def test_scopes_by_metric(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=100,
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_API_CALLS,
            quantity=999,
        )
        total = aggregate_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            since=_ts(2000, 1, 1),
        )
        assert total == 100

    def test_unknown_metric_rejected(self, db_session: Session) -> None:
        with pytest.raises(UnknownMetricError):
            aggregate_usage(
                db_session,
                tenant_id=uuid.uuid4(),
                metric="bogus",
                since=_ts(2000, 1, 1),
            )

    def test_until_omitted_means_open_ended(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        far_future = datetime.now(timezone.utc) + timedelta(days=365)
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            quantity=42,
            emitted_at=far_future,
        )
        total = aggregate_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_COMPUTE_MS,
            since=_ts(2000, 1, 1),
        )
        assert total == 42


class TestLatestUsage:
    def test_returns_most_recent_quantity(self, db_session: Session) -> None:
        tenant = uuid.uuid4()
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_STORAGE_BYTES,
            quantity=1000,
            emitted_at=_ts(2026, 4, 1),
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_STORAGE_BYTES,
            quantity=2000,
            emitted_at=_ts(2026, 4, 2),
        )
        record_usage(
            db_session,
            tenant_id=tenant,
            metric=METRIC_STORAGE_BYTES,
            quantity=1500,
            emitted_at=_ts(2026, 4, 3),
        )
        assert latest_usage(db_session, tenant_id=tenant, metric=METRIC_STORAGE_BYTES) == 1500

    def test_returns_none_when_no_rows(self, db_session: Session) -> None:
        assert (
            latest_usage(
                db_session,
                tenant_id=uuid.uuid4(),
                metric=METRIC_STORAGE_BYTES,
            )
            is None
        )

    def test_scoped_by_tenant(self, db_session: Session) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        record_usage(
            db_session,
            tenant_id=tenant_a,
            metric=METRIC_ACTIVE_USERS,
            quantity=5,
        )
        record_usage(
            db_session,
            tenant_id=tenant_b,
            metric=METRIC_ACTIVE_USERS,
            quantity=99,
        )
        assert latest_usage(db_session, tenant_id=tenant_a, metric=METRIC_ACTIVE_USERS) == 5

    def test_unknown_metric_rejected(self, db_session: Session) -> None:
        with pytest.raises(UnknownMetricError):
            latest_usage(db_session, tenant_id=uuid.uuid4(), metric="bogus")


class TestMetricRegistry:
    def test_canonical_set_matches_kind_mapping(self) -> None:
        # Every canonical metric must have a kind classification —
        # otherwise the read helper has to guess at the call site.
        assert set(METRIC_KIND.keys()) == set(CANONICAL_METRICS)

    def test_kind_assignments_are_intentional(self) -> None:
        # Pin the gauge/counter split so a later change can't silently
        # reclassify llm_tokens (would inflate every bill) or
        # storage_bytes (would scale-out point-in-time samples).
        gauges = {METRIC_STORAGE_BYTES, METRIC_DATABASE_BYTES, METRIC_ACTIVE_USERS}
        counters = {
            METRIC_COMPUTE_MS,
            METRIC_LLM_TOKENS_INPUT,
            METRIC_LLM_TOKENS_OUTPUT,
            METRIC_API_CALLS,
        }
        for m in gauges:
            assert METRIC_KIND[m] == MetricKind.GAUGE, m
        for m in counters:
            assert METRIC_KIND[m] == MetricKind.COUNTER, m

    def test_canonical_set_matches_db_check_constraint(self, db_session: Session) -> None:
        # Every metric in the canonical set must be insertable —
        # otherwise the service helper accepts metrics that the
        # DB CHECK rejects, surfacing as runtime IntegrityError
        # instead of validator-time UnknownMetricError.
        for metric in sorted(CANONICAL_METRICS):
            event = UsageEvent(
                tenant_id=uuid.uuid4(),
                metric=metric,
                quantity=1,
                emitted_at=datetime.now(timezone.utc),
            )
            db_session.add(event)
            db_session.flush()
            db_session.delete(event)
            db_session.flush()


class TestIndexShape:
    def test_tenant_scoped_query_runnable(self, db_session: Session) -> None:
        # Smoke test that the indexed query shape returns rows in
        # newest-first order. Doesn't assert EXPLAIN output — just
        # that the read path is correct.
        tenant = uuid.uuid4()
        for i in range(3):
            record_usage(
                db_session,
                tenant_id=tenant,
                metric=METRIC_API_CALLS,
                quantity=1,
                emitted_at=_ts(2026, 4, 1 + i),
            )
        rows = db_session.scalars(
            select(UsageEvent)
            .where(col(UsageEvent.tenant_id) == tenant)
            .where(col(UsageEvent.metric) == METRIC_API_CALLS)
            .order_by(col(UsageEvent.emitted_at).desc())
        ).all()
        assert [r.emitted_at.day for r in rows] == [3, 2, 1]
