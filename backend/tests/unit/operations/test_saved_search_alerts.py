"""Unit tests for saved-search alert evaluation + dispatch."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.core.auth.local import hash_password
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.events.domain_events import DomainEvent
from backend.models.search.saved_searches import SavedSearch
from backend.modules.saved_searches.alerts import (
    ALERT_VERB,
    MAX_NEW_HITS_PER_SEARCH,
    dispatch_saved_search_alerts,
    evaluate_saved_search,
)
from backend.modules.search.service import SearchHit

pytestmark = pytest.mark.unit


def _make_user(db_session: Session, email: str = "alerts@example.com") -> User:
    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


def _make_search(
    db_session: Session,
    user: User,
    *,
    name: str = "alerted",
    alert_enabled: bool = True,
    last_seen: list[str] | None = None,
) -> SavedSearch:
    s = SavedSearch(
        user_id=user.id,
        name=name,
        q="freshness:stale",
        filters={},
        alert_enabled=alert_enabled,
        last_seen_asset_ids=last_seen or [],
    )
    db_session.add(s)
    db_session.commit()
    db_session.refresh(s)
    return s


def _hit(name: str, project: uuid.UUID | None = None) -> SearchHit:
    return SearchHit(
        id=str(uuid.uuid4()),
        kind="document",
        name=name,
        description="",
        project_id=str(project) if project else None,
        owner_id=None,
    )


def _runner_returning(*hits: SearchHit):
    def runner(_session, _search):
        return tuple(hits)

    return runner


class TestEvaluate:
    def test_no_hits_no_notification(self, db_session: Session) -> None:
        u = _make_user(db_session)
        s = _make_search(db_session, u)
        result = evaluate_saved_search(db_session, s, runner=_runner_returning())
        assert result.notified is False
        assert result.new_hits == ()
        # Snapshot stays empty; last_alert_at unchanged.
        db_session.refresh(s)
        assert s.last_seen_asset_ids == []
        assert s.last_alert_at is None

    def test_first_run_seeds_snapshot_and_fires(self, db_session: Session) -> None:
        """An empty seen-set means EVERY current hit is "new" — the
        first run after enabling alerts on a stale saved search would
        page the user with the entire match set. This is intentional
        behavior; the API layer's PATCH alert_enabled toggle resets
        last_seen_asset_ids only when transitioning OFF→ON, so the
        snapshot is naturally seeded BEFORE the first alert tick."""
        u = _make_user(db_session)
        s = _make_search(db_session, u)
        h = _hit("doc-1")
        result = evaluate_saved_search(db_session, s, runner=_runner_returning(h))
        db_session.commit()
        assert result.notified is True
        assert len(result.new_hits) == 1
        db_session.refresh(s)
        assert h.id in s.last_seen_asset_ids
        assert s.last_alert_at is not None

    def test_only_new_hits_fire(self, db_session: Session) -> None:
        u = _make_user(db_session)
        old_hit = _hit("old")
        s = _make_search(db_session, u, last_seen=[old_hit.id])
        new_hit = _hit("new")
        result = evaluate_saved_search(
            db_session,
            s,
            runner=_runner_returning(old_hit, new_hit),
        )
        db_session.commit()
        assert result.notified is True
        assert [h.id for h in result.new_hits] == [new_hit.id]
        # Snapshot now includes BOTH ids (so re-running with same
        # input is a no-op).
        db_session.refresh(s)
        assert set(s.last_seen_asset_ids) == {old_hit.id, new_hit.id}

    def test_idempotent_when_no_diff(self, db_session: Session) -> None:
        u = _make_user(db_session)
        h = _hit("steady")
        s = _make_search(db_session, u, last_seen=[h.id])
        result = evaluate_saved_search(db_session, s, runner=_runner_returning(h))
        assert result.notified is False
        # Confirm via Notification table that nothing was inserted.
        rows = db_session.execute(select(Notification)).scalars().all()
        assert len(rows) == 0

    def test_creates_inbox_notification_for_owner(self, db_session: Session) -> None:
        u = _make_user(db_session)
        s = _make_search(db_session, u)
        h = _hit("hit-1")
        evaluate_saved_search(db_session, s, runner=_runner_returning(h))
        db_session.commit()
        notifs = db_session.execute(select(Notification)).scalars().all()
        assert len(notifs) == 1
        assert notifs[0].user_id == u.id
        assert notifs[0].delivery == "in_app"
        assert notifs[0].read_at is None

    def test_emits_domain_event_with_payload(self, db_session: Session) -> None:
        u = _make_user(db_session)
        s = _make_search(db_session, u, name="payload-probe")
        h = _hit("payload-hit")
        evaluate_saved_search(db_session, s, runner=_runner_returning(h))
        db_session.commit()
        events = (
            db_session.execute(select(DomainEvent).where(DomainEvent.verb == ALERT_VERB))
            .scalars()
            .all()
        )
        assert len(events) == 1
        evt = events[0]
        assert evt.actor_id == u.id
        assert evt.payload["saved_search_name"] == "payload-probe"
        assert evt.payload["new_hit_count"] == 1
        assert evt.payload["new_hits"][0]["id"] == h.id

    def test_caps_payload_at_max_per_search(self, db_session: Session) -> None:
        u = _make_user(db_session)
        s = _make_search(db_session, u)
        many = tuple(_hit(f"h{i}") for i in range(MAX_NEW_HITS_PER_SEARCH + 5))
        result = evaluate_saved_search(db_session, s, runner=_runner_returning(*many))
        db_session.commit()
        assert len(result.new_hits) == MAX_NEW_HITS_PER_SEARCH
        events = (
            db_session.execute(select(DomainEvent).where(DomainEvent.verb == ALERT_VERB))
            .scalars()
            .all()
        )
        # total_new_hits captures the un-truncated count for the
        # audit trail; new_hit_count is what landed in the payload.
        assert events[0].payload["total_new_hits"] == len(many)
        assert events[0].payload["new_hit_count"] == MAX_NEW_HITS_PER_SEARCH

    def test_overflow_leftover_hits_alert_next_tick(self, db_session: Session) -> None:
        """Critical regression: a burst of >MAX_NEW_HITS_PER_SEARCH
        new matches MUST NOT silently snapshot the un-fired tail —
        otherwise ids 101..N are "seen" before the user ever gets
        alerted about them, and stay buried forever (they'd never
        re-appear as "new" since the snapshot already contains them).

        The fix is to keep leftover ids OUT of the snapshot so the
        next tick treats them as new. This test pins that contract."""
        u = _make_user(db_session)
        s = _make_search(db_session, u)
        many = tuple(_hit(f"h{i}") for i in range(MAX_NEW_HITS_PER_SEARCH + 5))
        evaluate_saved_search(db_session, s, runner=_runner_returning(*many))
        db_session.commit()
        db_session.refresh(s)
        # Snapshot has the fired-on ids only; the 5 leftover ids are
        # NOT in the snapshot (so they fire next tick).
        snapshot = set(s.last_seen_asset_ids)
        leftover_ids = {h.id for h in many[MAX_NEW_HITS_PER_SEARCH:]}
        assert leftover_ids.isdisjoint(snapshot)
        # Run again with the SAME hit set: leftovers should now fire.
        result2 = evaluate_saved_search(db_session, s, runner=_runner_returning(*many))
        db_session.commit()
        assert result2.notified is True
        assert {h.id for h in result2.new_hits} == leftover_ids

    def test_snapshot_updates_to_full_current_set(self, db_session: Session) -> None:
        """When a saved search's match set DROPS items (e.g. assets
        archived), the next snapshot should reflect the current set —
        otherwise stale ids accumulate in last_seen_asset_ids and the
        JSONB column grows without bound."""
        u = _make_user(db_session)
        s = _make_search(
            db_session,
            u,
            last_seen=[str(uuid.uuid4()), str(uuid.uuid4())],  # stale
        )
        h = _hit("only-current")
        evaluate_saved_search(db_session, s, runner=_runner_returning(h))
        db_session.commit()
        db_session.refresh(s)
        # The two stale ids are gone; snapshot is exactly the
        # current match set.
        assert s.last_seen_asset_ids == [h.id]


class TestDispatch:
    def test_skips_disabled_searches(self, db_session: Session) -> None:
        u = _make_user(db_session)
        _make_search(db_session, u, name="off", alert_enabled=False)
        stats = dispatch_saved_search_alerts(db_session, runner=_runner_returning(_hit("x")))
        assert stats["searches_considered"] == 0
        assert stats["searches_notified"] == 0

    def test_processes_enabled_searches(self, db_session: Session) -> None:
        u = _make_user(db_session)
        _make_search(db_session, u, name="on1")
        _make_search(db_session, u, name="on2")
        stats = dispatch_saved_search_alerts(db_session, runner=_runner_returning(_hit("x")))
        assert stats["searches_considered"] == 2
        assert stats["searches_notified"] == 2
        assert stats["new_hits_total"] == 2

    def test_per_row_failure_does_not_abort_loop(self, db_session: Session) -> None:
        """If runner raises on one search the dispatcher logs +
        moves on; failure must not poison the next iteration's
        session state. Regression guard against missing
        rollback-on-failure: a Postgres exception leaves the
        session in aborted-tx state, and the next ORM read 500s."""
        u = _make_user(db_session)
        good = _make_search(db_session, u, name="good")
        bad = _make_search(db_session, u, name="bad")
        bad_id = bad.id

        def runner(_session, search: SavedSearch):
            if search.id == bad_id:
                raise RuntimeError("opensearch died")
            return (_hit("ok"),)

        stats = dispatch_saved_search_alerts(db_session, runner=runner)
        assert stats["failures"] == 1
        assert stats["searches_notified"] == 1
        # Confirm the good row's notification + snapshot DID land.
        db_session.refresh(good)
        assert good.last_alert_at is not None

    def test_orders_least_recently_alerted_first(self, db_session: Session) -> None:
        """Round-robin fairness: searches that have never alerted
        OR alerted longest ago go first when MAX_SEARCHES_PER_TICK
        kicks in. Without this, a fixed ordering by id could starve
        late-numbered rows on heavy fleets."""
        u = _make_user(db_session)
        old = _make_search(db_session, u, name="old")
        old.last_alert_at = datetime.now(timezone.utc) - timedelta(hours=1)
        new = _make_search(db_session, u, name="new")
        new.last_alert_at = datetime.now(timezone.utc)
        never = _make_search(db_session, u, name="never")
        db_session.add_all([old, new])
        db_session.commit()

        seen_order: list[uuid.UUID] = []

        def runner(_s, search: SavedSearch):
            seen_order.append(search.id)
            return ()

        dispatch_saved_search_alerts(db_session, runner=runner)
        # never (NULL) and old (oldest) precede new.
        assert seen_order.index(never.id) < seen_order.index(new.id)
        assert seen_order.index(old.id) < seen_order.index(new.id)
