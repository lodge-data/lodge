"""A library change behind a long data load answers busy instead of hanging.

Trash, restore, delete-forever, renames and undo take the project's access
lock, which a materialization also holds while it writes. A builder's deletes
hung behind running loads with no message. Each side here has its own
connection, as a worker and a web request do.
"""

from __future__ import annotations

import threading
import time
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.library import operations as library

pytestmark = pytest.mark.integration

_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended(CAST(:project AS text),1963))"


@pytest.fixture
def load_holding_the_project(engine):
    """A running materialization's hold on one project's access lock."""
    project_id = uuid.uuid4()
    connection = engine.connect()
    transaction = connection.begin()
    connection.execute(text(_LOCK), {"project": str(project_id)})
    yield project_id
    transaction.rollback()
    connection.close()


@pytest.fixture
def request_session(engine):
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection)
    yield session
    session.close()
    transaction.rollback()
    connection.close()


def test_a_person_waits_briefly_then_hears_the_project_is_busy(
    load_holding_the_project, request_session, monkeypatch
) -> None:
    monkeypatch.setattr(library, "LIBRARY_LOCK_WAIT", "300ms")
    started = time.monotonic()
    with pytest.raises(library.LibraryError) as refused:
        library.lock_project_library(request_session, load_holding_the_project)

    assert time.monotonic() - started < 5
    assert refused.value.status_code == 409
    assert str(refused.value) == library.BUSY_MESSAGE


def test_a_library_function_waits_the_same_bounded_time(
    load_holding_the_project, request_session, monkeypatch
) -> None:
    # The trash, restore and delete functions take the lock inside SQL; any
    # statement that waits on it shows the bound and the busy answer.
    monkeypatch.setattr(library, "LIBRARY_LOCK_WAIT", "300ms")
    with pytest.raises(library.LibraryError) as refused:
        library._execute(
            request_session, _LOCK, {"project": str(load_holding_the_project)}, bounded=True
        )

    assert refused.value.status_code == 409
    assert str(refused.value) == library.BUSY_MESSAGE


def test_the_bound_applies_to_one_statement_only(request_session) -> None:
    before = request_session.execute(text("SHOW lock_timeout")).scalar_one()
    library.lock_project_library(request_session, uuid.uuid4())

    assert request_session.execute(text("SHOW lock_timeout")).scalar_one() == before


def test_a_free_project_takes_the_lock_at_once(engine, request_session) -> None:
    project_id = uuid.uuid4()
    library.lock_project_library(request_session, project_id)

    with engine.connect() as other:
        taken = other.execute(
            text("SELECT pg_try_advisory_lock(hashtextextended(CAST(:p AS text),1963))"),
            {"p": str(project_id)},
        ).scalar_one()
    assert taken is False


def test_the_bound_is_restored_when_the_callers_code_raises(request_session) -> None:
    before = request_session.execute(text("SHOW lock_timeout")).scalar_one()
    with pytest.raises(RuntimeError):
        with library._bounded_lock_wait(request_session):
            request_session.execute(text("SELECT 1"))
            raise RuntimeError("after the statement")

    assert request_session.execute(text("SHOW lock_timeout")).scalar_one() == before


def test_background_work_waits_for_the_project_instead_of_failing_busy(
    engine, request_session, monkeypatch
) -> None:
    # A copy job takes the lock without a bound; its library calls then find
    # it already held and never start their own bounded wait.
    monkeypatch.setattr(library, "LIBRARY_LOCK_WAIT", "300ms")
    project_id = uuid.uuid4()
    holder = engine.connect()
    held = holder.begin()
    holder.execute(text(_LOCK), {"project": str(project_id)})
    release = threading.Timer(1.0, lambda: (held.rollback(), holder.close()))
    release.start()
    try:
        started = time.monotonic()
        library.wait_for_project_library(request_session, project_id)
        assert time.monotonic() - started >= 0.5
        library.lock_project_library(request_session, project_id)
    finally:
        release.join()
