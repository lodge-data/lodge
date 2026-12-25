"""Cancellation and late worker completion serialize on the same ingestion job."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.jobs.control import cancel_job
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers.runtime import update_job


def test_cancel_waits_for_the_worker_state_write(engine, owner_engine, access_fixture, monkeypatch):
    fixture = access_fixture
    identifier = uuid.uuid4()
    actor = uuid.UUID(fixture.principal.principal_id)
    with Session(owner_engine) as session:
        session.add(
            IngestionJob(
                id=identifier,
                project_id=fixture.project,
                tenant_id=fixture.tenant,
                started_by=actor,
                status="running",
                job_type="file_promotion",
            )
        )
        session.commit()
    worker_read, release_worker, cancellation_entered, cancellation_read = (
        threading.Event() for _ in range(4)
    )

    class WorkerSession(Session):
        def get(self, model, identity, **options):
            row = super().get(model, identity, **options)
            if model is IngestionJob:
                worker_read.set()
                assert release_worker.wait(5), "worker release timed out"
            return row

    class CancellationSession(Session):
        def get(self, model, identity, **options):
            if model is IngestionJob:
                cancellation_entered.set()
            row = super().get(model, identity, **options)
            if model is IngestionJob:
                cancellation_read.set()
            return row

    from backend.core.db import session as database

    monkeypatch.setattr(database, "_session_factory", lambda: Session(engine))
    monkeypatch.setattr(database, "_control_session_factory", lambda: Session(engine))
    monkeypatch.setattr("backend.api.jobs.control.get_session", lambda: CancellationSession(engine))
    user = AuthUser(
        user_id=str(actor),
        email="reader@example.test",
        display_name="Reader",
        tenant_id=fixture.tenant,
    )

    def complete():
        with tenant_scope(fixture.tenant), principal_scope(fixture.principal):
            update_job(identifier, session_factory=lambda: WorkerSession(engine), status="complete")

    def cancel():
        with tenant_scope(fixture.tenant), principal_scope(fixture.principal):
            try:
                return cancel_job(identifier, user)
            except HTTPException as error:
                return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        completion = pool.submit(complete)
        try:
            assert worker_read.wait(3)
            cancellation = pool.submit(cancel)
            assert cancellation_entered.wait(3)
            assert not cancellation_read.wait(0.5), (
                "cancellation read stale state while a worker held the row"
            )
        finally:
            release_worker.set()
        completion.result(timeout=5)
        assert cancellation.result(timeout=5) == 409
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        assert session.get(IngestionJob, identifier).status == "complete"
