"""A failed settings recheck must not poison the caller's transaction.

``refresh_overrides_if_stale`` runs on whatever session its caller holds,
including the metering admission in front of every object-storage put. It
swallows a failed probe; without a savepoint that left the transaction
aborted, so the admission's next statement failed with
``InFailedSqlTransaction`` and the put failed before reaching the provider.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.core.settings.store as store


@pytest.fixture
def recheck_due(monkeypatch) -> None:
    monkeypatch.setitem(store._recheck_state, "checked_at", 0.0)


def _failing_probe(session: Session):
    session.execute(text("SELECT * FROM lodge_no_such_relation"))


def test_failed_stamp_probe_leaves_the_caller_transaction_usable(
    db_session: Session, monkeypatch, recheck_due
) -> None:
    monkeypatch.setattr(store, "_current_stamp", _failing_probe)
    db_session.execute(text("CREATE TEMP TABLE caller_work (id int)"))
    db_session.execute(text("INSERT INTO caller_work VALUES (7)"))

    store.refresh_overrides_if_stale(db_session)

    assert db_session.execute(text("SELECT id FROM caller_work")).scalar_one() == 7


def test_failed_override_load_leaves_the_caller_transaction_usable(
    db_session: Session, monkeypatch, recheck_due
) -> None:
    monkeypatch.setattr(store, "_current_stamp", lambda session: object())
    monkeypatch.setattr(store, "load_overrides", _failing_probe)
    db_session.execute(text("CREATE TEMP TABLE caller_work (id int)"))
    db_session.execute(text("INSERT INTO caller_work VALUES (7)"))

    store.refresh_overrides_if_stale(db_session)

    assert db_session.execute(text("SELECT id FROM caller_work")).scalar_one() == 7
