"""Cancel semantics for pipeline runs.

Covers the user-visible contract: clicking cancel flips the DB row to
``cancelled`` immediately and survives a racing worker that finishes its
current batch. The Redis cancel flag is only an optimisation for a live
worker -- its absence (or failure) must not stop the cancel from sticking.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ops.checkpoint import complete_run, create_run, get_or_create_run
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.projects.projects import Project

pytestmark = pytest.mark.unit


def _make_run(
    db_session: Session,
    project: Project,
    *,
    status: str = "running",
    checkpoint_at: datetime | None = None,
) -> PipelineRun:
    run = PipelineRun(
        id=uuid.uuid4(),
        project_id=project.id,
        pipeline_type="entity_extraction",
        status=status,
        total_items=10,
        checkpoint_at=checkpoint_at,
    )
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)
    return run


class TestCancelEndpoint:
    def test_fresh_run_cancelled_immediately(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        redis_client,
    ) -> None:
        # A run that just started (no stale threshold crossed) must still
        # flip to "cancelled" in the same request the user made.
        run = _make_run(db_session, project, checkpoint_at=datetime.now(timezone.utc))

        resp = admin_client.post(
            f"/api/pipelines/{run.id}/cancel",
            params={"project_id": str(project.id)},
        )

        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"

        db_session.expire(run)
        refreshed = db_session.get(PipelineRun, run.id)
        assert refreshed is not None
        assert refreshed.status == "cancelled"
        assert refreshed.completed_at is not None
        assert redis_client.exists(f"lodge:cancel:{run.id}")

    def test_cancel_records_user_reason_in_error_log(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        redis_client,
    ) -> None:
        run = _make_run(db_session, project, checkpoint_at=datetime.now(timezone.utc))

        admin_client.post(
            f"/api/pipelines/{run.id}/cancel",
            params={"project_id": str(project.id)},
        )

        db_session.expire(run)
        refreshed = db_session.get(PipelineRun, run.id)
        assert refreshed is not None
        assert refreshed.error_log
        assert refreshed.error_log[-1]["item"] == "_user_cancel"

    def test_cancel_rejects_already_terminal_run(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        redis_client,
    ) -> None:
        run = _make_run(db_session, project, status="complete")

        resp = admin_client.post(
            f"/api/pipelines/{run.id}/cancel",
            params={"project_id": str(project.id)},
        )

        assert resp.status_code == 409

    def test_cancel_survives_redis_failure(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        redis_client,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # If the worker is already dead or Redis is down, the DB transition
        # still needs to go through -- otherwise the user is stuck with a
        # zombie "running" row they can never clean up from the UI.
        run = _make_run(db_session, project, checkpoint_at=datetime.now(timezone.utc))

        class _Broken:
            def setex(self, *args: object, **kwargs: object) -> None:
                raise RuntimeError("redis down")

        monkeypatch.setattr("backend.core.clients.redis.get_redis", lambda: _Broken())

        resp = admin_client.post(
            f"/api/pipelines/{run.id}/cancel",
            params={"project_id": str(project.id)},
        )

        assert resp.status_code == 200
        db_session.expire(run)
        refreshed = db_session.get(PipelineRun, run.id)
        assert refreshed is not None
        assert refreshed.status == "cancelled"


class TestCompleteRunGuard:
    def test_refuses_to_overwrite_cancelled(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # Race: user cancels mid-run, worker finishes its current batch
        # before seeing the Redis flag, __exit__ calls complete_run("complete").
        # The guard keeps the user's cancel intact.
        run = _make_run(db_session, project, status="cancelled")
        original_completed_at = run.completed_at

        complete_run(db_session, run, status="complete")

        db_session.expire(run)
        refreshed = db_session.get(PipelineRun, run.id)
        assert refreshed is not None
        assert refreshed.status == "cancelled"
        assert refreshed.completed_at == original_completed_at

    def test_running_run_transitions_normally(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        run = _make_run(db_session, project, status="running")

        complete_run(db_session, run, status="complete")

        db_session.expire(run)
        refreshed = db_session.get(PipelineRun, run.id)
        assert refreshed is not None
        assert refreshed.status == "complete"
        assert refreshed.completed_at is not None


class TestGetOrCreateRunGuard:
    def test_create_run_normalizes_long_pipeline_type(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        long_pipeline_type = (
            "wikidata_sync:Wikidata GLP-1 Regulator Payer Guideline Entities batch 002"
        )

        run = create_run(
            db_session,
            project.id,
            long_pipeline_type,
            total_items=41,
        )

        assert run.pipeline_type != long_pipeline_type
        assert len(run.pipeline_type) == 64
        assert run.pipeline_type.startswith("wikidata_sync:Wikidata GLP-1 Regulator")

    def test_get_or_create_run_resumes_normalized_long_pipeline_type(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        long_pipeline_type = (
            "wikidata_sync:Wikidata GLP-1 Regulator Payer Guideline Entities batch 002"
        )
        existing = get_or_create_run(
            db_session,
            project.id,
            long_pipeline_type,
            total_items=41,
            resume_key="wikidata:entities:batch-002",
        )

        resumed = get_or_create_run(
            db_session,
            project.id,
            long_pipeline_type,
            total_items=42,
            resume_key="wikidata:entities:batch-002",
        )

        assert resumed.id == existing.id
        assert len(resumed.pipeline_type) == 64
        assert resumed.total_items == 42

    def test_cancelled_run_not_resurrected_by_matching_resume_key(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        # A new extraction with the same resume_key as a cancelled run must
        # start a fresh run, not flip the cancelled one back to "running".
        # Before this guard, the stored resume_key matched and the scan
        # silently un-cancelled the user's cancel.
        cancelled = PipelineRun(
            id=uuid.uuid4(),
            project_id=project.id,
            pipeline_type="entity_extraction",
            status="cancelled",
            total_items=10,
            last_checkpoint={"resume_key": "docs:v1", "next_index": 3},
        )
        db_session.add(cancelled)
        db_session.commit()
        cancelled_id = cancelled.id

        new_run = get_or_create_run(
            db_session,
            project.id,
            "entity_extraction",
            total_items=10,
            resume_key="docs:v1",
        )

        assert new_run.id != cancelled_id
        db_session.expire(cancelled)
        refreshed = db_session.get(PipelineRun, cancelled_id)
        assert refreshed is not None
        assert refreshed.status == "cancelled"

    def test_running_run_still_resumed_by_matching_resume_key(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        existing = PipelineRun(
            id=uuid.uuid4(),
            project_id=project.id,
            pipeline_type="entity_extraction",
            status="running",
            total_items=10,
            last_checkpoint={"resume_key": "docs:v1", "next_index": 3},
        )
        db_session.add(existing)
        db_session.commit()

        run = get_or_create_run(
            db_session,
            project.id,
            "entity_extraction",
            total_items=10,
            resume_key="docs:v1",
        )

        assert run.id == existing.id
        assert run.status == "running"
