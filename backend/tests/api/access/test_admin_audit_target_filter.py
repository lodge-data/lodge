"""Integration tests for ``GET /api/admin/audit?target_type=&target_id=``."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ops.audit_log import record_event
from backend.models.audit.logs import AuditLog

pytestmark = pytest.mark.integration


def _seed(
    db_session: Session,
    *,
    event_type: str,
    target_type: str | None = None,
    target_id: str | None = None,
    actor_email: str = "probe@x.local",
) -> AuditLog:
    """Seed via the canonical writer so prev_hash + row_hash land."""
    record_event(
        session=db_session,
        event_type=event_type,
        actor_email=actor_email,
        target_type=target_type,
        target_id=target_id,
        details={},
    )
    stmt = (
        select(AuditLog)
        .where(
            AuditLog.event_type == event_type,
            AuditLog.actor_email == actor_email,
        )
        .order_by(AuditLog.created_at.desc())
        .limit(1)
    )
    return db_session.exec(stmt).first()


class TestTargetTypeFilter:
    def test_filters_to_one_target_type(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        user_event = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-1",
        )
        project_event = _seed(
            db_session,
            event_type="admin.project.update",
            target_type="project",
            target_id="project-1",
        )
        res = admin_client.get("/api/admin/audit", params={"target_type": "user", "limit": 500})
        assert res.status_code == 200, res.text
        ids = {e["id"] for e in res.json()["events"]}
        assert str(user_event.id) in ids
        assert str(project_event.id) not in ids

    def test_zero_match_returns_empty_with_total_zero(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="u",
        )
        res = admin_client.get(
            "/api/admin/audit",
            params={"target_type": "no_such_kind", "limit": 500},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["events"] == []
        assert body["total"] == 0


class TestTargetIdFilter:
    def test_filters_to_one_target_id(self, admin_client: TestClient, db_session: Session) -> None:
        a = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-A",
        )
        b = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-B",
        )
        res = admin_client.get("/api/admin/audit", params={"target_id": "user-A", "limit": 500})
        assert res.status_code == 200
        ids = {e["id"] for e in res.json()["events"]}
        assert str(a.id) in ids
        assert str(b.id) not in ids


class TestCombinedTargetFilter:
    def test_target_type_and_id_combined(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        # Same target_id under different target_types — operator
        # wants both axes filtered to disambiguate.
        user_x = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="42",
        )
        project_x = _seed(
            db_session,
            event_type="admin.project.update",
            target_type="project",
            target_id="42",
        )
        res = admin_client.get(
            "/api/admin/audit",
            params={"target_type": "user", "target_id": "42", "limit": 500},
        )
        assert res.status_code == 200
        ids = {e["id"] for e in res.json()["events"]}
        assert str(user_x.id) in ids
        assert str(project_x.id) not in ids


class TestTargetCombinedWithExistingFilters:
    def test_target_plus_actor_email(self, admin_client: TestClient, db_session: Session) -> None:
        match = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-X",
            actor_email="actor-A@x.local",
        )
        wrong_actor = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-X",
            actor_email="actor-B@x.local",
        )
        wrong_target = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-Y",
            actor_email="actor-A@x.local",
        )
        res = admin_client.get(
            "/api/admin/audit",
            params={
                "target_type": "user",
                "target_id": "user-X",
                "actor_email": "actor-A@x.local",
                "limit": 500,
            },
        )
        assert res.status_code == 200
        ids = {e["id"] for e in res.json()["events"]}
        assert str(match.id) in ids
        assert str(wrong_actor.id) not in ids
        assert str(wrong_target.id) not in ids

    def test_target_plus_event_type(self, admin_client: TestClient, db_session: Session) -> None:
        match = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-X",
        )
        wrong_event = _seed(
            db_session,
            event_type="admin.user.delete",
            target_type="user",
            target_id="user-X",
        )
        res = admin_client.get(
            "/api/admin/audit",
            params={
                "target_type": "user",
                "target_id": "user-X",
                "event_type": "admin.user.update",
                "limit": 500,
            },
        )
        assert res.status_code == 200
        ids = {e["id"] for e in res.json()["events"]}
        assert str(match.id) in ids
        assert str(wrong_event.id) not in ids


class TestNoFilterUnchanged:
    def test_filter_omitted_returns_unfiltered(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        a = _seed(
            db_session,
            event_type="admin.user.update",
            target_type="user",
            target_id="user-A",
        )
        b = _seed(
            db_session,
            event_type="admin.project.update",
            target_type="project",
            target_id="project-A",
        )
        res = admin_client.get("/api/admin/audit", params={"limit": 500})
        assert res.status_code == 200
        ids = {e["id"] for e in res.json()["events"]}
        assert str(a.id) in ids
        assert str(b.id) in ids


class TestPydanticBounds:
    def test_target_type_too_long_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.get(
            "/api/admin/audit",
            params={"target_type": "x" * 65, "limit": 500},
        )
        assert res.status_code == 422

    def test_target_id_too_long_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.get(
            "/api/admin/audit",
            params={"target_id": "x" * 257, "limit": 500},
        )
        assert res.status_code == 422
