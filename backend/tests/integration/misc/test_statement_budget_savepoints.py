"""A bounded public read can recover a refused subquery without losing its budget."""

import time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.core.db.statement_budget import StatementBudgetExceeded, statement_budget

pytestmark = pytest.mark.integration


def test_database_refusal_can_roll_back_its_savepoint_under_a_budget(db_session):
    with statement_budget(statement_ms=100, total_seconds=2):
        with pytest.raises(DBAPIError), db_session.begin_nested():
            db_session.execute(text("SELECT 1/0"))
        assert db_session.scalar(text("SELECT 1")) == 1
        assert db_session.scalar(
            text("SELECT current_setting('statement_timeout')::interval <= interval '100ms'")
        )


def test_expired_budget_still_allows_savepoint_recovery(db_session):
    with statement_budget(statement_ms=100, total_seconds=0.02):
        with pytest.raises(StatementBudgetExceeded), db_session.begin_nested():
            time.sleep(0.03)
            db_session.execute(text("SELECT 1"))
    assert db_session.scalar(text("SELECT 1")) == 1


def test_budget_applies_before_identity_stamping(engine, monkeypatch):
    from sqlmodel import Session

    from backend.core.db import access_settings

    observed = []
    original = access_settings._stamp

    def inspect_stamp(connection, info):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_setting('statement_timeout')::interval "
                "BETWEEN interval '1 millisecond' AND interval '100 milliseconds'"
            )
            observed.append(cursor.fetchone()[0])
        return original(connection, info)

    monkeypatch.setattr(access_settings, "_stamp", inspect_stamp)
    with statement_budget(statement_ms=100, total_seconds=2), Session(engine) as s:
        assert s.scalar(text("SELECT 1")) == 1
    assert observed and all(observed)


def test_spreadsheet_tool_times_out_database_work_and_releases_transaction(
    db_session, engine, monkeypatch
):
    import uuid

    from sqlmodel import Session

    from backend.core.agent.spreadsheet import query_tools

    backend_pids = []
    tool = query_tools.QuerySpreadsheetWorkspaceTool(lambda: Session(engine), uuid.uuid4())

    def slow_query(_tool_input):
        with Session(engine) as session:
            backend_pids.append(session.scalar(text("SELECT pg_backend_pid()")))
            session.execute(text("SELECT pg_sleep(2)"))
        return {}

    monkeypatch.setattr(query_tools, "_TOOL_STATEMENT_TIMEOUT_MS", 100)
    monkeypatch.setattr(query_tools, "_TOOL_DATABASE_BUDGET_SECONDS", 5)
    monkeypatch.setattr(tool, "_execute_budgeted", slow_query)
    started = time.monotonic()
    # The reader process runs this method; called here so the patched limits apply.
    with pytest.raises(DBAPIError):
        tool._execute_sync({"action": "list"})
    assert time.monotonic() - started < 1.5
    assert backend_pids
    state = db_session.execute(
        text("SELECT state FROM pg_stat_activity WHERE pid = :pid"), {"pid": backend_pids[0]}
    ).scalar_one_or_none()
    assert state != "idle in transaction"
    assert state != "idle in transaction (aborted)"


def test_spreadsheet_tool_server_closes_an_idle_transaction(db_session, engine, monkeypatch):
    import uuid

    from sqlmodel import Session

    from backend.core.agent.spreadsheet import query_tools

    backend_pids = []
    tool = query_tools.QuerySpreadsheetWorkspaceTool(lambda: Session(engine), uuid.uuid4())

    def idle_query(_tool_input):
        with Session(engine) as session:
            backend_pids.append(session.scalar(text("SELECT pg_backend_pid()")))
            time.sleep(0.5)
            session.execute(text("SELECT 1"))
        return {}

    monkeypatch.setattr(query_tools, "_TOOL_IDLE_TRANSACTION_TIMEOUT_MS", 100)
    monkeypatch.setattr(tool, "_execute_budgeted", idle_query)
    # The reader process runs this method; called here so the patched limits apply.
    with pytest.raises(DBAPIError):
        tool._execute_sync({"action": "list"})
    assert backend_pids
    state = db_session.execute(
        text("SELECT state FROM pg_stat_activity WHERE pid = :pid"), {"pid": backend_pids[0]}
    ).scalar_one_or_none()
    assert state is None


def test_nested_idle_budget_never_loosens_an_existing_limit(engine):
    from sqlmodel import Session

    with (
        Session(engine) as session,
        statement_budget(statement_ms=1000, total_seconds=5, idle_transaction_ms=2000),
    ):
        session.execute(text("SET LOCAL idle_in_transaction_session_timeout = '0'"))
        assert session.scalar(
            text("SELECT current_setting('idle_in_transaction_session_timeout') = '2s'")
        )
        session.execute(text("SET LOCAL idle_in_transaction_session_timeout = '500ms'"))
        with statement_budget(statement_ms=1000, total_seconds=5, idle_transaction_ms=1000):
            assert session.scalar(
                text("SELECT current_setting('idle_in_transaction_session_timeout') = '500ms'")
            )


def test_idle_budget_ends_with_the_transaction(engine):
    from backend.core.db.statement_budget import _IDLE_STAMPED_KEY

    with engine.connect() as connection:
        original = connection.scalar(text("SHOW idle_in_transaction_session_timeout"))
        connection.rollback()
        with statement_budget(statement_ms=1000, total_seconds=5, idle_transaction_ms=500):
            assert connection.scalar(
                text("SELECT current_setting('idle_in_transaction_session_timeout') = '500ms'")
            )
            connection.rollback()
        assert _IDLE_STAMPED_KEY not in connection.info
        assert connection.scalar(text("SHOW idle_in_transaction_session_timeout")) == original


@pytest.mark.parametrize("idle", [0, -1])
def test_idle_budget_requires_a_positive_limit(idle):
    with pytest.raises(ValueError, match="idle_transaction_ms must be positive"):
        with statement_budget(statement_ms=1000, total_seconds=1, idle_transaction_ms=idle):
            pass
