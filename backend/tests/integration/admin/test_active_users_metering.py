"""Integration tests for the active_users gauge sampler."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.usage.events import UsageEvent
from backend.modules.metering import METRIC_ACTIVE_USERS
from backend.modules.metering.active_users_sampler import sample_active_users

pytestmark = pytest.mark.integration


@contextmanager
def _metering_on() -> Iterator[None]:
    prior = settings.metering_enabled
    settings.metering_enabled = True
    try:
        yield
    finally:
        settings.metering_enabled = prior


def _seed_event(
    session: Session,
    *,
    actor_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None = None,
    emitted_at: datetime | None = None,
    verb: str = "test.event",
) -> DomainEvent:
    """Create one DomainEvent row with the given actor + tenant +
    timestamp. Helper centralizes the boilerplate so tests stay
    focused on the scenario, not row construction."""

    ev = DomainEvent(
        actor_id=actor_id,
        tenant_id=tenant_id,
        emitted_at=emitted_at if emitted_at is not None else datetime.now(timezone.utc),
        verb=verb,
        payload={},
    )
    session.add(ev)
    session.flush()
    return ev


def _events_for_metric(session: Session) -> list[UsageEvent]:
    return list(session.scalars(select(UsageEvent).where(UsageEvent.metric == METRIC_ACTIVE_USERS)))


class TestCountsDistinctActiveUsers:
    def test_single_user_emits_one_event(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        _seed_event(db_session, actor_id=admin_user.id)
        with _metering_on():
            counts = sample_active_users(db_session)
        assert counts == {None: 1}
        rows = _events_for_metric(db_session)
        assert len(rows) == 1
        assert rows[0].quantity == 1
        assert rows[0].metric == METRIC_ACTIVE_USERS

    def test_multiple_distinct_users(
        self,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        _seed_event(db_session, actor_id=admin_user.id)
        _seed_event(db_session, actor_id=normal_user.id)
        with _metering_on():
            counts = sample_active_users(db_session)
        assert counts == {None: 2}

    def test_same_user_multiple_events_counts_once(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # Three events from the same user → still 1 active user.
        # The DAU semantic is "distinct" — anything else would
        # over-count session-heavy users.
        for _ in range(3):
            _seed_event(db_session, actor_id=admin_user.id)
        with _metering_on():
            counts = sample_active_users(db_session)
        assert counts == {None: 1}

    def test_null_actor_excluded(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # System-generated events (scheduled tasks, notification
        # dispatcher) have actor_id=NULL. Those aren't users and
        # MUST NOT inflate DAU.
        _seed_event(db_session, actor_id=admin_user.id)
        _seed_event(db_session, actor_id=None)
        _seed_event(db_session, actor_id=None)
        with _metering_on():
            counts = sample_active_users(db_session)
        assert counts == {None: 1}

    def test_event_outside_window_excluded(
        self,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # Default window is 24h. An event from 25h ago shouldn't
        # be counted.
        now = datetime.now(timezone.utc)
        _seed_event(db_session, actor_id=admin_user.id, emitted_at=now)
        _seed_event(
            db_session,
            actor_id=normal_user.id,
            emitted_at=now - timedelta(hours=25),
        )
        with _metering_on():
            counts = sample_active_users(db_session, now=now)
        assert counts == {None: 1}

    def test_custom_window_hours(
        self,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # Same scenario as window-exclusion test, but with
        # window_hours=48: now both users are inside the window.
        now = datetime.now(timezone.utc)
        _seed_event(db_session, actor_id=admin_user.id, emitted_at=now)
        _seed_event(
            db_session,
            actor_id=normal_user.id,
            emitted_at=now - timedelta(hours=25),
        )
        with _metering_on():
            counts = sample_active_users(db_session, window_hours=48, now=now)
        assert counts == {None: 2}


class TestPerTenantScope:
    def test_groups_by_tenant_id(
        self,
        db_session: Session,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # Each tenant gets its own row. Same actor active in two
        # tenants is counted under each.
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        _seed_event(db_session, actor_id=admin_user.id, tenant_id=tenant_a)
        _seed_event(db_session, actor_id=normal_user.id, tenant_id=tenant_a)
        _seed_event(db_session, actor_id=admin_user.id, tenant_id=tenant_b)

        with _metering_on():
            counts = sample_active_users(db_session)
        assert counts == {tenant_a: 2, tenant_b: 1}

        rows = _events_for_metric(db_session)
        assert len(rows) == 2
        by_tenant = {r.tenant_id: r.quantity for r in rows}
        assert by_tenant == {tenant_a: 2, tenant_b: 1}

    def test_null_tenant_bucket_distinct_from_real_tenant(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # NULL tenant = "instance default" bucket. Same actor in
        # both NULL and a real tenant gets two rows: one for each
        # bucket.
        tenant = uuid.uuid4()
        _seed_event(db_session, actor_id=admin_user.id, tenant_id=None)
        _seed_event(db_session, actor_id=admin_user.id, tenant_id=tenant)

        with _metering_on():
            counts = sample_active_users(db_session)
        assert counts == {None: 1, tenant: 1}


class TestDetailsPayload:
    def test_window_recorded_in_details(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        _seed_event(db_session, actor_id=admin_user.id)
        with _metering_on():
            sample_active_users(db_session, window_hours=168)
        rows = _events_for_metric(db_session)
        assert len(rows) == 1
        assert rows[0].details is not None
        assert rows[0].details["window_hours"] == 168
        # Cutoff is recorded as an ISO-8601 string for forward-compat
        # with cross-language dashboards.
        assert "cutoff" in rows[0].details
        assert isinstance(rows[0].details["cutoff"], str)


class TestDisabledByDefault:
    def test_no_event_when_metering_disabled(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        _seed_event(db_session, actor_id=admin_user.id)
        # Metering off (default) — sampler short-circuits.
        counts = sample_active_users(db_session)
        assert counts == {}
        assert _events_for_metric(db_session) == []


class TestEdgeCases:
    def test_no_events_in_window_emits_nothing(self, db_session: Session) -> None:
        # Empty stream → no rows. Distinguishing "zero active" from
        # "no signal" requires enumerating tenants; deferred per
        # the module docstring.
        with _metering_on():
            counts = sample_active_users(db_session)
        assert counts == {}
        assert _events_for_metric(db_session) == []

    def test_zero_window_refused(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        _seed_event(db_session, actor_id=admin_user.id)
        with _metering_on():
            counts = sample_active_users(db_session, window_hours=0)
        # window_hours=0 is a misconfiguration; the sampler refuses
        # rather than emit a meaningless instant-window count.
        assert counts == {}
        assert _events_for_metric(db_session) == []

    def test_negative_window_refused(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        _seed_event(db_session, actor_id=admin_user.id)
        with _metering_on():
            counts = sample_active_users(db_session, window_hours=-5)
        assert counts == {}
        assert _events_for_metric(db_session) == []

    def test_naive_now_coerced_to_utc(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # Tests / DB reads sometimes hand back naive timestamps;
        # the sampler must coerce so the cutoff arithmetic doesn't
        # raise a TypeError on a tz-naive comparison.
        _seed_event(db_session, actor_id=admin_user.id)
        naive_now = datetime.now()
        with _metering_on():
            counts = sample_active_users(db_session, now=naive_now)
        assert counts == {None: 1}
