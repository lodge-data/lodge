"""Run model bundle jobs through the production worker after the request that queued them.

The hermetic suite runs no broker. Offers are collected instead, and ``run_queued_bundle_jobs``
delivers each one to ``execute_bundle_job`` with the worker's own session semantics, once the
request has returned, as a worker would.

The worker claims and finishes a job in the explicit system scope, where production hands it the
privileged system engine; it reads and writes the model as the requester, on the runtime role.
Every session here follows the same rule: the owner role while the system scope is active, the
runtime role otherwise.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.runtime import run_lease
from backend.modules.modeling import bundle_jobs
from backend.tests.support.test_database import RUNTIME_ROLE
from backend.workers import access_context, model_bundle_jobs

_offers: list[uuid.UUID] = []


def _restore_runtime_role(connection: Connection) -> None:
    """Hand the shared test connection back to the runtime role.

    Issued on the connection after the worker's session has ended, at whatever transaction level
    is current, so no later savepoint rollback can bring the owner role back into a request.
    """

    connection.exec_driver_sql(f'SET ROLE "{RUNTIME_ROLE}"')


@contextmanager
def _worker_identity(session: Session) -> Iterator[Session]:
    if access_context.system_access_active():
        session.execute(text("SET ROLE NONE"))
    yield session


def install_bundle_job_worker(
    monkeypatch: pytest.MonkeyPatch, db_session: Session, session_factory: Any
) -> list[uuid.UUID]:
    connection = db_session.get_bind()

    @contextmanager
    def production_session() -> Iterator[Session]:
        try:
            with (
                Session(bind=connection, join_transaction_mode="create_savepoint") as session,
                _worker_identity(session),
            ):
                yield session
        finally:
            _restore_runtime_role(connection)
            # The HTTP fixture shares one identity map across requests.
            db_session.expire_all()

    @contextmanager
    def lifecycle_session() -> Iterator[Session]:
        try:
            with session_factory() as session, _worker_identity(session):
                yield session
        finally:
            _restore_runtime_role(connection)

    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(model_bundle_jobs, "get_session", production_session)
    monkeypatch.setattr(model_bundle_jobs, "progress_session", lifecycle_session)
    monkeypatch.setattr(
        model_bundle_jobs, "run_lease", partial(run_lease, session_factory=lifecycle_session)
    )
    _offers.clear()
    monkeypatch.setattr(
        bundle_jobs,
        "dispatch_bundle_job",
        lambda *, run_id, project_branch_id: _offers.append(run_id),
    )
    return _offers


def offer_bundle_job(run_id: uuid.UUID) -> None:
    """Offer a job again, as the recovery sweep does for one left queued."""

    _offers.append(run_id)


def run_queued_bundle_jobs() -> None:
    """Deliver every queued offer to the worker, oldest first."""

    while _offers:
        run_id = _offers.pop(0)
        with principal_scope(None), access_context.scheduler_access_scope():
            model_bundle_jobs.execute_bundle_job(run_id)


@dataclass(frozen=True)
class BundleJobOutcome:
    """What a bundle request finally produced, shaped like the response it used to give.

    ``status_code`` is the request's own status when it was refused outright, the job's
    ``error.status`` when the job failed, and ``success_status`` when it succeeded.
    """

    status_code: int
    body: dict[str, Any]
    job: dict[str, Any] | None

    @property
    def text(self) -> str:
        return str(self.body)

    def json(self) -> dict[str, Any]:
        return self.body


def finish_bundle_request(client: TestClient, response, *, success_status: int, result):
    """Run the job a bundle request queued and return what it produced.

    ``result(job)`` maps the succeeded job to the body the request used to answer with.
    """

    if response.status_code != 202:
        return BundleJobOutcome(response.status_code, response.json(), None)
    run_queued_bundle_jobs()
    job = client.get(response.headers["location"])
    assert job.status_code == 200, job.text
    body = job.json()
    if body["status"] == "succeeded":
        return BundleJobOutcome(success_status, result(body), body)
    if body["status"] == "failed":
        error = body["error"]
        return BundleJobOutcome(
            error["status"], {"detail": {"code": error["code"], "message": error["message"]}}, body
        )
    raise AssertionError(f"Bundle job did not finish: {body}")


def register_bundle(client: TestClient, model_id: str, file_id: str) -> BundleJobOutcome:
    """Register a project file's bundle and return the version it became."""

    response = client.post(f"/api/models/{model_id}/versions/from-file", json={"file_id": file_id})
    return finish_bundle_request(
        client, response, success_status=201, result=lambda job: job["model_version"]
    )


__all__ = [
    "BundleJobOutcome",
    "finish_bundle_request",
    "install_bundle_job_worker",
    "offer_bundle_job",
    "register_bundle",
    "run_queued_bundle_jobs",
]
