"""Integration tests for GET /api/notifications + POST /read."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.notifications import (
    create_subscription,
    dispatch_event_now,
)
from backend.tests.support.notification_fixtures import notification_reader_membership  # noqa: F401

pytestmark = pytest.mark.integration


def _seed_inbox(
    db_session: Session,
    project: Project,
    user: User,
    verbs: list[str],
) -> list[uuid.UUID]:
    """Create one in-app subscription for `user` on `project`, then
    emit + dispatch each verb. Returns the notification row ids so
    tests can assert against specific rows."""
    create_subscription(
        db_session,
        user_id=user.id,
        project_id=project.id,
        delivery="in_app",
    )
    ids: list[uuid.UUID] = []
    for v in verbs:
        ev = DomainEvent(
            verb=v,
            project_id=project.id,
            payload={},
        )
        db_session.add(ev)
        db_session.commit()
        db_session.refresh(ev)
        dispatch_event_now(db_session, ev)
        db_session.commit()
    # List inbox to recover ids — the endpoint test already covers
    # that, but ids here are only used for mark-read tests.
    from backend.modules.notifications import list_inbox

    ids = [n.id for n in list_inbox(db_session, user.id)]
    return ids


class TestList:
    def test_empty_for_new_user(self, user_client: TestClient) -> None:
        res = user_client.get("/api/notifications")
        assert res.status_code == 200
        assert res.json() == {"notifications": [], "unread_count": 0}

    def test_returns_inbox_with_unread_count(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_inbox(db_session, project, normal_user, ["p.a", "p.b"])
        body = user_client.get("/api/notifications").json()
        assert len(body["notifications"]) == 2
        assert body["unread_count"] == 2
        # Each row has the denormalized asset fields — null here since
        # the events had no asset scope.
        for n in body["notifications"]:
            assert n["delivery"] == "in_app"
            assert n["read_at"] is None

    def test_saved_search_alert_inbox_round_trip(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        """Closes the loop between the scheduler replay and the
        notification verb render: a real
        saved_search.alert produced by ``evaluate_saved_search``
        flows through the JOIN-based inbox endpoint and arrives
        with the verb + scrubbed payload the frontend formatter
        consumes. Without this, a flush/visibility bug in the
        evaluator → join path would surface as a generic
        '{kind} update' label in the inbox."""
        from backend.models.search.saved_searches import SavedSearch
        from backend.modules.saved_searches.alerts import evaluate_saved_search
        from backend.modules.search.service import SearchHit

        # The inbox rechecks that the reader can open the alert's first match.
        document = Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="payload-probe-doc",
            source_path="/alerts/payload-probe-doc",
        )
        db_session.add(document)
        db_session.commit()
        s = SavedSearch(
            tenant_id=project.tenant_id,
            user_id=normal_user.id,
            name="alert-probe",
            q="freshness:stale",
            filters={},
            alert_enabled=True,
            last_seen_asset_ids=[],
        )
        db_session.add(s)
        db_session.commit()
        db_session.refresh(s)

        def runner(_session, _search):
            return (
                SearchHit(
                    id=str(document.id),
                    kind="document",
                    name="payload-probe-doc",
                    description="",
                    project_id=str(project.id),
                    owner_id=None,
                ),
            )

        evaluate_saved_search(db_session, s, runner=runner)
        db_session.commit()

        body = user_client.get("/api/notifications").json()
        rows = [n for n in body["notifications"] if n["verb"] == "saved_search.alert"]
        assert len(rows) == 1
        row = rows[0]
        assert row["payload"]["saved_search_name"] == "alert-probe"
        assert row["payload"]["new_hit_count"] == 1
        # Payload-allowlist scrub: keys NOT in the formatter's
        # consumed set must be stripped to defend against the
        # temporal-access pattern (saved-search owner loses access
        # to a project but the cached payload still surfaces names
        # of assets in that project).
        assert "new_hits" not in row["payload"]
        assert "q" not in row["payload"]
        # saved_search_id IS allowed — drives the inbox-row
        # clickthrough back to /search?saved_search=<id>. UUID, no
        # info-leak: only the saved-search owner ever receives this
        # notification, so they already own the id.
        assert row["payload"]["saved_search_id"] == str(s.id)

    def test_inbox_row_carries_verb_and_payload(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        """The inbox endpoint denormalizes the source DomainEvent's
        verb + payload onto each row so the frontend can render
        verb-aware labels (e.g. "matched 3 new assets") instead of
        falling back to a generic "{kind} update". Without these
        fields the NotificationCenter has no way to distinguish a
        saved_search.alert from any other event."""
        from backend.modules.notifications import (
            create_subscription,
            dispatch_event_now,
        )

        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        ev = DomainEvent(
            verb="asset.tag.added",
            project_id=project.id,
            payload={"label": "pii", "color": "#ff0000"},
        )
        db_session.add(ev)
        db_session.commit()
        db_session.refresh(ev)
        dispatch_event_now(db_session, ev)
        db_session.commit()

        body = user_client.get("/api/notifications").json()
        assert len(body["notifications"]) == 1
        row = body["notifications"][0]
        assert row["verb"] == "asset.tag.added"
        assert row["payload"] == {"label": "pii", "color": "#ff0000"}

    def test_inbox_row_carries_actor_display_name(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
        admin_user: User,
    ) -> None:
        """The LEFT OUTER JOIN onto users surfaces actor_display_name
        on each row so the inbox can render attribution ("By Mark")
        without an N+1 lookup. Email NOT exposed — display_name is
        public per the activity-feed hydration."""
        from backend.modules.notifications import (
            create_subscription,
            dispatch_event_now,
        )

        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        # admin_user is the actor (different from normal_user, the
        # recipient — otherwise the dispatcher's actor-skip rule
        # filters this row out entirely).
        ev = DomainEvent(
            verb="asset.tag.added",
            project_id=project.id,
            actor_id=admin_user.id,
            payload={"label": "attribution-probe"},
        )
        db_session.add(ev)
        db_session.commit()
        db_session.refresh(ev)
        dispatch_event_now(db_session, ev)
        db_session.commit()

        body = user_client.get("/api/notifications").json()
        match = next(
            n for n in body["notifications"] if n["payload"].get("label") == "attribution-probe"
        )
        assert match["actor_id"] == str(admin_user.id)
        assert match["actor_display_name"] == admin_user.display_name

    def test_inbox_row_actor_null_for_system_event(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        """System events (actor_id NULL) flow through the LEFT OUTER
        JOIN with display_name=None — same shape as the activity
        feed, so the frontend's actorLabel helper handles both
        surfaces consistently."""
        from backend.modules.notifications import (
            create_subscription,
            dispatch_event_now,
        )

        create_subscription(
            db_session,
            user_id=normal_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        ev = DomainEvent(
            verb="asset.tag.added",
            project_id=project.id,
            actor_id=None,
            payload={"label": "system-probe"},
        )
        db_session.add(ev)
        db_session.commit()
        db_session.refresh(ev)
        dispatch_event_now(db_session, ev)
        db_session.commit()

        body = user_client.get("/api/notifications").json()
        match = next(
            n for n in body["notifications"] if n["payload"].get("label") == "system-probe"
        )
        assert match["actor_id"] is None
        assert match["actor_display_name"] is None

    def test_unread_only_filter(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        ids = _seed_inbox(db_session, project, normal_user, ["p.a", "p.b"])
        user_client.post("/api/notifications/read", json={"ids": [str(ids[0])]})
        body = user_client.get("/api/notifications?unread_only=true").json()
        assert len(body["notifications"]) == 1
        assert body["unread_count"] == 1
        # Remaining one is the one we did NOT mark read.
        assert body["notifications"][0]["id"] != str(ids[0])

    def test_only_own_notifications(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Seed normal_user's inbox. Admin user should see their own
        # (empty) inbox, not normal_user's.
        _seed_inbox(db_session, project, normal_user, ["p.a"])
        body = admin_client.get("/api/notifications").json()
        assert body["notifications"] == []

    def test_unread_count_is_global_not_page_scoped(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # 3 unread items, ?limit=1 returns a single row — but
        # unread_count must still report the real total. The header
        # badge reads this value; clamping it to the page would
        # silently mislead the user about how many items are waiting.
        _seed_inbox(db_session, project, normal_user, ["p.a", "p.b", "p.c"])
        body = user_client.get("/api/notifications?limit=1").json()
        assert len(body["notifications"]) == 1
        assert body["unread_count"] == 3

    def test_unread_count_endpoint_returns_only_badge_payload(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_inbox(db_session, project, normal_user, ["p.a", "p.b"])

        res = user_client.get("/api/notifications/unread-count")

        assert res.status_code == 200
        assert res.json() == {"unread_count": 2}

    def test_unread_count_endpoint_is_user_scoped(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_inbox(db_session, project, normal_user, ["p.a"])

        res = admin_client.get("/api/notifications/unread-count")

        assert res.status_code == 200
        assert res.json() == {"unread_count": 0}

    def test_limit_out_of_range_is_422(self, user_client: TestClient) -> None:
        assert user_client.get("/api/notifications?limit=0").status_code == 422
        assert user_client.get("/api/notifications?limit=10000").status_code == 422


class TestMarkRead:
    def test_marks_rows(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        ids = _seed_inbox(db_session, project, normal_user, ["p.a", "p.b"])
        res = user_client.post(
            "/api/notifications/read",
            json={"ids": [str(ids[0]), str(ids[1])]},
        )
        assert res.status_code == 200
        assert res.json() == {"updated": 2}
        # Confirm via the list endpoint that read_at is now set.
        body = user_client.get("/api/notifications").json()
        for n in body["notifications"]:
            assert n["read_at"] is not None

    def test_already_read_is_zero_update(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        ids = _seed_inbox(db_session, project, normal_user, ["p.a"])
        user_client.post("/api/notifications/read", json={"ids": [str(ids[0])]})
        res = user_client.post("/api/notifications/read", json={"ids": [str(ids[0])]})
        assert res.status_code == 200
        assert res.json() == {"updated": 0}

    def test_cannot_mark_other_users_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Seed normal_user's inbox, then try to mark-read through the
        # admin_client (different user). Ownership filter in SQL
        # means updated=0, and normal_user's row stays unread.
        ids = _seed_inbox(db_session, project, normal_user, ["p.a"])
        res = admin_client.post("/api/notifications/read", json={"ids": [str(ids[0])]})
        assert res.status_code == 200
        assert res.json() == {"updated": 0}
        # Confirm normal_user's row is still unread via a DB re-read.
        from backend.modules.notifications import list_inbox

        db_session.expire_all()
        inbox = list_inbox(db_session, normal_user.id)
        assert inbox[0].read_at is None

    def test_empty_ids_is_zero(self, user_client: TestClient) -> None:
        res = user_client.post("/api/notifications/read", json={"ids": []})
        assert res.status_code == 200
        assert res.json() == {"updated": 0}

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        # No Authorization header — must be rejected before touching
        # the DB. Every mutation endpoint in this file needs the gate.
        res = client.post("/api/notifications/read", json={"ids": []})
        assert res.status_code == 401
        res = client.get("/api/notifications")
        assert res.status_code == 401
        res = client.get("/api/notifications/unread-count")
        assert res.status_code == 401


class TestMarkAllRead:
    def test_marks_all_rows_not_just_current_page(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        _seed_inbox(db_session, project, normal_user, ["p.a", "p.b", "p.c"])
        page = user_client.get("/api/notifications?limit=1").json()
        assert len(page["notifications"]) == 1
        assert page["unread_count"] == 3

        res = user_client.post("/api/notifications/read-all", json={})

        assert res.status_code == 200
        assert res.json() == {"updated": 3}
        body = user_client.get("/api/notifications").json()
        assert body["unread_count"] == 0
        assert all(n["read_at"] is not None for n in body["notifications"])

    def test_unauthenticated_is_401(self, client: TestClient) -> None:
        res = client.post("/api/notifications/read-all", json={})
        assert res.status_code == 401
