"""Integration tests for /api/admin/slo/overview."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.operations.scheduled_task_states import ScheduledTaskState

pytestmark = pytest.mark.integration


class TestOverviewEndpoint:
    def test_admin_gets_overview(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/slo/overview")
        assert res.status_code == 200, res.text
        body = res.json()
        assert "summary" in body
        assert "tasks" in body
        # Registry returns the full list unconditionally.
        assert body["summary"]["total"] >= 1
        for t in body["tasks"]:
            assert set(t.keys()) >= {
                "task_name",
                "description",
                "cron",
                "enabled",
                "status",
            }
            assert t["status"] in (
                "healthy",
                "stale",
                "failing",
                "running",
                "unknown",
            )

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/slo/overview")
        assert res.status_code in (401, 403)

    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/slo/overview")
        assert res.status_code == 401

    def test_failing_state_surfaces_in_overview(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        """Seed a failure row for one registered task and verify the
        endpoint reports it as ``failing`` with the error string.
        Regression guard for the state→status mapping silently losing
        the error field."""
        import backend.core.ops.scheduled_tasks as task_ops

        task = task_ops.get_registry()[0]
        now = datetime.now(timezone.utc)
        existing = db_session.get(ScheduledTaskState, task.name)
        if existing is None:
            existing = ScheduledTaskState(task_name=task.name)
            db_session.add(existing)
        existing.last_run_at = now - timedelta(minutes=2)
        existing.last_status = "failure"
        existing.last_error = "slo-test-sentinel-error"
        existing.next_run_at = now + timedelta(minutes=3)
        db_session.commit()

        res = admin_client.get("/api/admin/slo/overview")
        assert res.status_code == 200, res.text
        body = res.json()
        row = next(t for t in body["tasks"] if t["task_name"] == task.name)
        assert row["status"] == "failing"
        assert row["last_error"] == "slo-test-sentinel-error"
        assert body["summary"]["failing"] >= 1

    def test_response_shape_has_stale_threshold(self, admin_client: TestClient) -> None:
        """Regression guard: ``stale_threshold_at`` must be in the
        response even when null, so frontends can render a tooltip
        without probing for undefined keys."""
        res = admin_client.get("/api/admin/slo/overview")
        assert res.status_code == 200
        for t in res.json()["tasks"]:
            assert "stale_threshold_at" in t
