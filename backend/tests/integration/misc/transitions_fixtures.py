"""Fixtures shared by the transitions read tests: a published roster and its worker."""

from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any

import anyio.to_thread
import pytest
from sqlmodel import Session

from backend.api.ontology import entity_summary_budget, restricted_projection_cache
from backend.config import settings
from backend.models.projects.projects import Project
from backend.modules.ontology.timeseries import (
    cohort_execution,
    summary_integrity,
    summary_projection,
    summary_projection_wait,
    summary_result_cache,
)
from backend.tests.integration.misc import transitions_support as support
from backend.tests.support.database_roles import owner_role
from backend.tests.support.read_cache import commit_boundary
from backend.tests.support.worker_job_helpers import client as redis_client_fixture
from backend.workers import summary_integrity as integrity_worker

PLAYERS = int(os.environ.get("LODGE_TRANSITIONS_PLAYERS", "240"))


class SummaryWorker:
    """The refresh worker, run on demand: queued shapes build when a read waits for them."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.queued: dict[str, dict[str, Any]] = {}
        self.builds: list[str] = []

    def queue(self, descriptor: dict[str, Any]) -> bool:
        self.queued[str(descriptor["_stable_prefix"])] = descriptor
        return True

    async def wait(self, context: Any) -> bool:
        return await anyio.to_thread.run_sync(self.build, str(context.stable_prefix))

    def build(self, stable_prefix: str | None = None) -> bool:
        built = False
        for prefix, descriptor in list(self.queued.items()):
            if stable_prefix is not None and prefix != stable_prefix:
                continue
            if summary_projection.refresh_summary_shape(self.session, descriptor):
                self.builds.append(str(descriptor["_shape_id"]))
                built = True
        return built or stable_prefix is None


@pytest.fixture(name="summary_builds")
def summary_builds_fixture(
    monkeypatch: pytest.MonkeyPatch, db_session: Session, request: pytest.FixtureRequest
) -> "SummaryWorker":
    """Summary caches in isolated Redis, and a refresh worker that builds on demand.

    A read of a never-built shape queues its build and waits for it, as in
    production; here the wait runs the worker's own refresh for that shape.
    """

    redis_server = redis_client_fixture.__wrapped__()
    client = next(redis_server)
    request.addfinalizer(redis_server.close)
    monkeypatch.setattr(summary_result_cache, "_client", lambda: client)
    monkeypatch.setattr(summary_projection, "_client", lambda: client)
    monkeypatch.setattr(summary_integrity, "cache_client", lambda: client)
    monkeypatch.setattr(integrity_worker, "cache_client", lambda: client)
    monkeypatch.setattr(restricted_projection_cache, "cache_client", lambda: client)
    monkeypatch.setattr(
        restricted_projection_cache.summary_redis_budget,
        "write",
        lambda client, entries, *, ttl: all(client.set(k, v, ex=ttl) for k, v in entries.items()),
    )

    @contextmanager
    def system_session():
        with owner_role(db_session):
            yield db_session

    monkeypatch.setattr(integrity_worker.runtime, "get_session", system_session)
    monkeypatch.setattr(
        integrity_worker.verify_summary_integrity,
        "send",
        integrity_worker.verify_summary_integrity.fn,
    )
    monkeypatch.setattr(settings, "ontology_summary_refresh_debounce_seconds", 0)
    # Every statement of a test runs in one transaction; a child session could not
    # see its uncommitted rows, so cohort chunks are read on the test's session.
    monkeypatch.setattr(cohort_execution, "_child_session_slot_count", lambda _session: 0)
    # Read serially, a large per-row cohort outlasts the request budget sized for
    # parallel production reads; the budget is not what these tests measure.
    monkeypatch.setattr(entity_summary_budget, "_SUMMARY_STATEMENT_BUDGET_MS", 600_000)
    worker = SummaryWorker(db_session)
    monkeypatch.setattr(summary_projection, "queue_summary_shape_refresh", worker.queue)
    monkeypatch.setattr(summary_projection_wait, "wait_for_summary_projection", worker.wait)
    return worker


@pytest.fixture(name="roster")
def roster_fixture(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, summary_builds
) -> support.Dataset:
    dataset = support.publish(db_session, project, monkeypatch, support.generate(PLAYERS))
    commit_boundary(db_session)
    return dataset
