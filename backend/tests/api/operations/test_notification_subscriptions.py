"""Tests for the self-serve + admin notification-subscription surfaces.

The service layer is covered by
backend/tests/unit/test_notification_subscriptions.py — this file
covers the HTTP contract: ownership isolation, admin scoping, shared
validation error shapes.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.notifications.subscriptions import create_subscription

pytestmark = pytest.mark.integration


def _make_project(db_session: Session, owner: User) -> Project:
    project = Project(name=f"p-{uuid.uuid4()}", owner_id=owner.id)
    db_session.add(project)
    db_session.commit()
    db_session.refresh(project)
    return project


class TestSelfServeList:
    def test_returns_only_callers_subscriptions(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        project = _make_project(db_session, admin_user)
        create_subscription(
            db_session,
            user_id=admin_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        # Create a second row for a different user to prove the list
        # doesn't leak across users.
        other = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Other User",
            auth_provider="local",
            is_active=True,
        )
        db_session.add(other)
        db_session.commit()
        db_session.refresh(other)
        create_subscription(
            db_session,
            user_id=other.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()

        response = admin_client.get("/api/notifications/subscriptions")
        assert response.status_code == 200
        rows = response.json()
        assert len(rows) == 1
        assert rows[0]["user_id"] == str(admin_user.id)


class TestSelfServeCreate:
    def test_creates_for_caller(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        project = _make_project(db_session, admin_user)
        response = admin_client.post(
            "/api/notifications/subscriptions",
            json={"project_id": str(project.id), "delivery": "in_app"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["user_id"] == str(admin_user.id)
        assert body["project_id"] == str(project.id)
        assert body["delivery"] == "in_app"
        assert body["paused_at"] is None

    def test_rejects_invalid_delivery(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        project = _make_project(db_session, admin_user)
        response = admin_client.post(
            "/api/notifications/subscriptions",
            json={"project_id": str(project.id), "delivery": "carrier-pigeon"},
        )
        assert response.status_code == 400

    def test_duplicate_scope_returns_existing_row(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        # The service layer is idempotent on scope; the HTTP surface
        # surfaces that as a successful 201 with the existing row.
        project = _make_project(db_session, admin_user)
        first = admin_client.post(
            "/api/notifications/subscriptions",
            json={"project_id": str(project.id), "delivery": "in_app"},
        )
        second = admin_client.post(
            "/api/notifications/subscriptions",
            json={"project_id": str(project.id), "delivery": "in_app"},
        )
        assert first.status_code == 201
        assert second.status_code == 201
        assert first.json()["id"] == second.json()["id"]


class TestSelfServeOwnership:
    def test_cannot_patch_another_users_sub(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        other = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Other User",
            auth_provider="local",
            is_active=True,
        )
        db_session.add(other)
        db_session.commit()
        db_session.refresh(other)
        project = _make_project(db_session, other)
        other_sub = create_subscription(
            db_session,
            user_id=other.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()

        response = admin_client.patch(
            f"/api/notifications/subscriptions/{other_sub.id}",
            json={"delivery": "email"},
        )
        # 404 not 403 — same as "doesn't exist" to avoid leaking
        # existence of other users' rows.
        assert response.status_code == 404

    def test_cannot_delete_another_users_sub(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        other = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Other User",
            auth_provider="local",
            is_active=True,
        )
        db_session.add(other)
        db_session.commit()
        db_session.refresh(other)
        project = _make_project(db_session, other)
        other_sub = create_subscription(
            db_session,
            user_id=other.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()

        response = admin_client.delete(f"/api/notifications/subscriptions/{other_sub.id}")
        assert response.status_code == 404


class TestSelfServePauseResume:
    def test_pause_then_resume(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        project = _make_project(db_session, admin_user)
        sub = create_subscription(
            db_session,
            user_id=admin_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()

        paused = admin_client.post(f"/api/notifications/subscriptions/{sub.id}/pause")
        assert paused.status_code == 200
        assert paused.json()["paused_at"] is not None

        resumed = admin_client.post(f"/api/notifications/subscriptions/{sub.id}/resume")
        assert resumed.status_code == 200
        assert resumed.json()["paused_at"] is None


class TestAdminOnBehalfOf:
    def test_admin_can_create_for_other_user(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        target = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Target",
            auth_provider="local",
            is_active=True,
        )
        db_session.add(target)
        db_session.commit()
        db_session.refresh(target)
        project = _make_project(db_session, admin_user)

        response = admin_client.post(
            f"/api/admin/users/{target.id}/subscriptions",
            json={"project_id": str(project.id), "delivery": "email"},
        )
        assert response.status_code == 201
        assert response.json()["user_id"] == str(target.id)
        assert response.json()["delivery"] == "email"

    def test_admin_list_scoped_to_target(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        target = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Target",
            auth_provider="local",
            is_active=True,
        )
        db_session.add(target)
        db_session.commit()
        db_session.refresh(target)
        project = _make_project(db_session, admin_user)
        create_subscription(
            db_session,
            user_id=target.id,
            project_id=project.id,
            delivery="in_app",
        )
        # Admin's own row — shouldn't appear in the target's list.
        create_subscription(
            db_session,
            user_id=admin_user.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()

        response = admin_client.get(f"/api/admin/users/{target.id}/subscriptions")
        assert response.status_code == 200
        rows = response.json()
        assert len(rows) == 1
        assert rows[0]["user_id"] == str(target.id)

    def test_admin_404_on_unknown_user(self, admin_client: TestClient):
        response = admin_client.get(f"/api/admin/users/{uuid.uuid4()}/subscriptions")
        assert response.status_code == 404

    def test_admin_400_on_unknown_project_id(
        self,
        admin_client: TestClient,
        db_session: Session,
    ):
        target = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Target",
            auth_provider="local",
            is_active=True,
        )
        db_session.add(target)
        db_session.commit()
        db_session.refresh(target)

        response = admin_client.post(
            f"/api/admin/users/{target.id}/subscriptions",
            json={"project_id": str(uuid.uuid4()), "delivery": "email"},
        )
        assert response.status_code == 400

    def test_admin_cannot_edit_sub_under_wrong_user_path(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        # Sub belongs to user A; admin hits the endpoint with user B
        # in the path. Must 404 — the path+id pair doesn't exist,
        # even though the sub id alone does.
        other = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Other",
            auth_provider="local",
            is_active=True,
        )
        other_target = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Other Target",
            auth_provider="local",
            is_active=True,
        )
        db_session.add_all([other, other_target])
        db_session.commit()
        db_session.refresh(other)
        db_session.refresh(other_target)
        project = _make_project(db_session, admin_user)
        sub = create_subscription(
            db_session,
            user_id=other.id,
            project_id=project.id,
            delivery="in_app",
        )
        db_session.commit()

        response = admin_client.patch(
            f"/api/admin/users/{other_target.id}/subscriptions/{sub.id}",
            json={"delivery": "email"},
        )
        assert response.status_code == 404


class TestAuthGates:
    def test_non_admin_blocked_on_admin_surface(
        self,
        user_client: TestClient,
        db_session: Session,
    ):
        target = User(
            email=f"u-{uuid.uuid4()}@t.local",
            display_name="Target",
            auth_provider="local",
            is_active=True,
        )
        db_session.add(target)
        db_session.commit()
        db_session.refresh(target)
        response = user_client.get(f"/api/admin/users/{target.id}/subscriptions")
        assert response.status_code in (401, 403)

    def test_anonymous_blocked_on_self_surface(self, client: TestClient):
        response = client.get("/api/notifications/subscriptions")
        assert response.status_code == 401


class TestNotificationActivityPreferences:
    def test_catalog_requires_authentication(self, client: TestClient):
        response = client.get("/api/notifications/subscriptions/event-types")
        assert response.status_code == 401

    def test_catalog_available_to_non_admin(self, user_client: TestClient):
        from backend.modules.events.registry import DOMAIN_EVENT_SPECS

        response = user_client.get("/api/notifications/subscriptions/event-types")
        assert response.status_code == 200
        rows = response.json()
        assert {row["value"] for row in rows} == {
            spec.verb for spec in DOMAIN_EVENT_SPECS if not spec.deprecated
        }
        assert all(row["label"] and row["category"] for row in rows)
        assert "ontology.contract_incomplete" in {row["value"] for row in rows}

    def test_saved_activity_survives_default_subscription_refresh(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        from backend.modules.notifications.subscriptions import verb_matches_patterns
        from backend.modules.ontology.status.events import (
            ensure_default_ontology_admin_subscriptions,
        )

        project = _make_project(db_session, admin_user)
        created = admin_client.post(
            "/api/notifications/subscriptions",
            json={
                "project_id": str(project.id),
                "delivery": "in_app",
                "verb_patterns": {"include": ["ontology.*"]},
            },
        )
        assert created.status_code == 201
        patterns = {
            "include": ["ontology.resolution_needs_review"],
            "exclude": ["ontology.contract_incomplete"],
        }
        updated = admin_client.patch(
            f"/api/notifications/subscriptions/{created.json()['id']}",
            json={"verb_patterns": patterns},
        )
        assert updated.status_code == 200
        ensure_default_ontology_admin_subscriptions(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
        )
        db_session.flush()
        result = admin_client.get("/api/notifications/subscriptions").json()
        saved = next(row for row in result if row["id"] == created.json()["id"])
        assert saved["verb_patterns"] == patterns
        assert not verb_matches_patterns("ontology.contract_incomplete", saved["verb_patterns"])
        assert not verb_matches_patterns("ontology.relationships_blocked", saved["verb_patterns"])
        assert verb_matches_patterns("ontology.resolution_needs_review", saved["verb_patterns"])
