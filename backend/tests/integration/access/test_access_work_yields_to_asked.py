"""A drain reaches a job a person starts after one transaction of refreshes.

Claim order puts a view-as step ahead of older refreshes, but only when a drain
claims. A drain that leased 200 records ran them for minutes first, so a
view-as session started meanwhile waited for the whole lease. A drain now
leases one transaction's worth of refreshes per claim.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access import governance_worker as worker
from backend.tests.integration.access.test_access_work_claim_order import _queue
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration


def test_a_view_as_step_started_during_a_refresh_runs_after_that_transaction(
    owner_engine, access_fixture, monkeypatch
):
    f = access_fixture
    with owner_engine.begin() as connection:
        for n in range(worker.RECORDS_PER_TRANSACTION * 3):
            _queue(connection, f, "record", age_seconds=600 - n, target=str(uuid.uuid4()))
    ran: list[str] = []
    asked: list[uuid.UUID] = []

    def classify(session, *, project_id, kind, items):
        ran.append(f"records:{len(items)}")
        if not asked:
            # The administrator presses "View as" while the first transaction runs.
            with owner_engine.begin() as connection:
                asked.append(
                    _queue(
                        connection,
                        f,
                        "check_access",
                        requested_by=uuid.uuid4(),
                        age_seconds=0,
                        payload='{"view_as_session_id": "%s", "step": "prepare"}' % uuid.uuid4(),
                    )
                )

    def run_single(session, *, item, cache, open_session=None):
        ran.append(item.kind)

    monkeypatch.setattr(worker, "process_records", classify)
    monkeypatch.setattr(worker, "_run_single", run_single)
    try:
        handled, _ = worker._drain_batches(lambda: Session(owner_engine), max_batches=10)

        per_transaction = f"records:{worker.RECORDS_PER_TRANSACTION}"
        assert ran == [per_transaction, "check_access", per_transaction, per_transaction]
        assert handled == worker.RECORDS_PER_TRANSACTION * 3 + 1
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM access_work WHERE project_id = :p"), {"p": f.project}
            )
