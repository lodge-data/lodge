"""The actual runner heartbeat must survive exhaustion of the API work pool."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.api.modeling import runner_auth, runner_routes
from backend.core.db.session import get_control_session
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.modules.modeling.runner_leases import runner_state
from backend.tests.support.model_runner_fixtures import RunnerHarness, video_world
from backend.tests.support.test_database import RUNTIME_ROLE

pytestmark = pytest.mark.integration


def test_heartbeat_auth_branch_lookup_and_renewal_avoid_an_exhausted_work_pool(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    harness = RunnerHarness(admin_client, db_session, monkeypatch, world)
    run_id = harness.admit()
    harness.step()
    claimed = harness.claim()
    assert claimed.status_code == 200, claimed.text
    lease = claimed.json()["lease_token"]
    db_session.expire_all()
    before = runner_state(db_session.get(ModelRun, run_id))["lease_expires_at"]

    # A real, checked-out connection exhausts this pool. Any main-pool use by
    # authentication, branch lookup, or renewal now raises a checkout timeout.
    work_engine = create_engine(
        db_session.get_bind().engine.url,
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.1,
    )
    calls = []

    def work_session() -> Session:
        return Session(work_engine)

    def control_session() -> Session:
        calls.append("control")
        return get_control_session()

    monkeypatch.setattr(runner_auth, "get_session", work_session, raising=False)
    monkeypatch.setattr(runner_routes, "get_session", work_session)
    monkeypatch.setattr(runner_auth, "get_control_session", control_session)
    monkeypatch.setattr(runner_routes, "get_control_session", control_session)
    try:
        with work_engine.connect():
            assert work_engine.pool.checkedout() == 1
            beat = harness.heartbeat(run_id, lease, message="Tracking", percent=40)
            assert beat.status_code == 200, beat.text
            assert beat.json()["cancel_requested"] is False
            assert len(calls) == 3  # token authentication, run branch, renewal
            assert datetime.fromisoformat(beat.json()["lease_expires_at"]) > datetime.fromisoformat(
                before
            )
            db_session.expire_all()
            running = db_session.get(ModelRun, run_id)
            assert running.status == "running"
            assert running.progress["percent"] == 40
            assert datetime.fromisoformat(
                runner_state(running)["lease_expires_at"]
            ) == datetime.fromisoformat(beat.json()["lease_expires_at"])

            # Isolation and lease checks still execute on the reserved pool.
            rejected = harness.heartbeat(run_id, "0" * 32)
            assert rejected.status_code == 409
            assert rejected.json()["detail"]["code"] == "lease_lost"
            assert harness.heartbeat(uuid.uuid4(), lease).status_code == 404
    finally:
        work_engine.dispose()


def test_a_blocked_heartbeat_statement_is_bounded_and_can_retry(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    harness = RunnerHarness(admin_client, db_session, monkeypatch, world)
    run_id = harness.admit()
    harness.step()
    claim = harness.claim()
    lease = claim.json()["lease_token"]
    ready, release = threading.Event(), threading.Event()
    lock_key = uuid.uuid4().int % (2**63)
    original_heartbeat = runner_routes.record_heartbeat
    errors = []
    timeout_codes = []

    def waiting_heartbeat(session, runner, identity, body):
        try:
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
        except OperationalError as error:
            timeout_codes.append(error.orig.pgcode)
            raise
        return original_heartbeat(session, runner, identity, body)

    monkeypatch.setattr(runner_routes, "record_heartbeat", waiting_heartbeat)

    def block_run() -> None:
        try:
            with Session(db_session.get_bind().engine) as blocker:
                blocker.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
                ready.set()
                release.wait(3)
                blocker.rollback()
        except Exception as error:
            errors.append(error)
            ready.set()

    blocker = threading.Thread(target=block_run)
    blocker.start()
    try:
        assert ready.wait(3)
        assert not errors
        monkeypatch.setattr(runner_routes, "_HEARTBEAT_DB_TIMEOUT_MS", 100)
        response = harness.heartbeat(run_id, lease)
        assert response.status_code == 503  # a cancelled statement is retryable
        assert len(timeout_codes) == 1 and timeout_codes[0] in {"57014", "55P03"}
    finally:
        release.set()
        blocker.join(timeout=5)
    assert not blocker.is_alive()
    assert not errors
    # The test app wraps this savepoint-owned session instead of closing it.
    db_session.rollback()
    assert harness.heartbeat(run_id, lease).status_code == 200


def test_inference_heartbeat_bounds_a_real_row_lock_and_can_retry(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = video_world(admin_client, db_session, project, admin_user)
    harness = RunnerHarness(admin_client, db_session, monkeypatch, world)
    owner = create_engine(database_url)
    table = "inference_heartbeat_lock_" + uuid.uuid4().hex
    ready, release = threading.Event(), threading.Event()
    errors, timeout_codes = [], []
    with owner.begin() as connection:
        connection.execute(text(f"CREATE TABLE {table} (id integer PRIMARY KEY)"))
        connection.execute(text(f"INSERT INTO {table} VALUES (1)"))
        connection.execute(text(f"GRANT SELECT, UPDATE ON {table} TO {RUNTIME_ROLE}"))

    def wait_for_row(session, runner, identity, token):
        try:
            session.execute(text(f"SELECT id FROM {table} WHERE id=1 FOR UPDATE"))
        except OperationalError as error:
            timeout_codes.append(error.orig.pgcode)
            raise
        return utcnow() + timedelta(seconds=30)

    def block_row():
        try:
            with owner.connect() as connection:
                connection.execute(text(f"SELECT id FROM {table} WHERE id=1 FOR UPDATE"))
                ready.set()
                release.wait(3)
                connection.rollback()
        except Exception as error:
            errors.append(error)
            ready.set()

    monkeypatch.setattr(runner_routes, "heartbeat_inference", wait_for_row)
    monkeypatch.setattr(runner_routes, "_HEARTBEAT_DB_TIMEOUT_MS", 100)
    path = f"/inference/{uuid.uuid4()}/heartbeat"
    blocker = threading.Thread(target=block_row)
    blocker.start()
    try:
        assert ready.wait(3) and not errors
        response = harness.call("POST", path, json={"lease_token": "private-test-lease"})
        assert response.status_code == 503  # a cancelled statement is retryable
        assert len(timeout_codes) == 1 and timeout_codes[0] in {"57014", "55P03"}
    finally:
        release.set()
        blocker.join(timeout=5)
        assert not blocker.is_alive()
        db_session.rollback()
        try:
            assert not errors
            assert (
                harness.call("POST", path, json={"lease_token": "private-test-lease"}).status_code
                == 200
            )
        finally:
            db_session.rollback()
            with owner.begin() as connection:
                connection.execute(text(f"DROP TABLE {table}"))
            owner.dispose()
