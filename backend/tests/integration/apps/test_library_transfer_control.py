"""Worker leases fail closed in HTTP, on cancellation, and after a takeover."""

from __future__ import annotations

import os
import uuid
from datetime import timedelta

import pytest
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope, request_principal_scope
from backend.models.assets.library_transfers import LibraryTransfer
from backend.models.base import utcnow
from backend.modules.library.transfers.control import (
    TransferCancelled,
    TransferControl,
    TransferLeaseLost,
    claim,
    ledger_session,
)
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context, runtime


def test_worker_control_survives_revocation_without_content_owner_access(
    monkeypatch, owner_engine: Engine, access_fixture: AccessFixture
):
    f = access_fixture
    job_id = uuid.uuid4()
    with Session(owner_engine) as session:
        session.add(
            LibraryTransfer(
                id=job_id,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=f.principal.principal_id,
                request={"operation": "copy", "items": []},
                total=3,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        session.commit()
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(owner_engine))
    with principal_scope(None), access_context.scheduler_access_scope():
        first, request = claim(job_id)
        assert request["project_id"] == f.project
        assert claim(job_id) is None
        old = TransferControl(job_id, first)
        with principal_scope(f.principal):
            old.checkpoint(label="Copying", total=8, completed=1)
        with ledger_session() as session:
            job = session.get(LibraryTransfer, job_id)
            job.lease_until = utcnow() - timedelta(seconds=1)
            session.add(job)
            session.commit()
        second, _ = claim(job_id)
        assert first != second
        with pytest.raises(TransferLeaseLost):
            old.checkpoint()
        assert old.finish("succeeded") is False
        current = TransferControl(job_id, second)
        with ledger_session() as session:
            job = session.get(LibraryTransfer, job_id)
            job.cancel_requested = True
            job.results_count = 1
            session.add(job)
            session.commit()
        with pytest.raises(TransferCancelled):
            current.checkpoint()
        assert current.finish("succeeded", archive_key="never-published.zip") is False
        with ledger_session() as session:
            job = session.get(LibraryTransfer, job_id)
            assert job.state == "cancelled" and job.archive_key is None
            assert job.message == "Copies already completed remain in the destination."
            assert job.completed == 1 and job.total == 8
        assert claim(job_id) is None
        with request_principal_scope(), pytest.raises(RuntimeError, match="system worker"):
            with ledger_session():
                pytest.fail("HTTP handling reached the owner pool")
