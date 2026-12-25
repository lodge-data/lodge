"""A deadlock the database broke is contention: the item retries without spending its budget."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import DBAPIError

from backend.modules.permissions.data_access import governance_worker


def _database_error(pgcode: str) -> DBAPIError:
    return DBAPIError("SELECT 1", {}, SimpleNamespace(pgcode=pgcode))


@pytest.mark.parametrize("pgcode", ["55P03", "40P01"])
def test_contention_defers(pgcode):
    assert governance_worker._deferral(_database_error(pgcode)) == (
        governance_worker.AWAITING_DATA_UPDATE
    )


@pytest.mark.parametrize("pgcode", ["42501", "23514", "XX000"])
def test_other_database_errors_fail(pgcode):
    assert governance_worker._deferral(_database_error(pgcode)) is None


def _record(project, index: int, asset_kind: str):
    import uuid

    from backend.modules.permissions.data_access.work import WorkItem

    return WorkItem(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=project,
        kind="record",
        asset_kind=asset_kind,
        target_id=str(uuid.UUID(int=index)),
        principal_kind=None,
        rule_id=None,
        payload={},
        processed=0,
        total=None,
        cursor=None,
        attempts=1,
        requested_by=None,
    )


@pytest.mark.parametrize(
    ("asset_kind", "transaction_size"),
    [("entity", 25), ("relationship", 5)],
)
def test_a_record_batch_holds_the_project_lock_a_bounded_number_of_records(
    monkeypatch, asset_kind, transaction_size
):
    import uuid

    project = uuid.uuid4()
    items = [_record(project, index, asset_kind) for index in range(governance_worker.BATCH)]
    transactions: list[list] = []
    monkeypatch.setattr(
        governance_worker, "_guarded", lambda _open, group, _run: transactions.append(group)
    )

    governance_worker._run_batch(lambda: None, items)

    assert max(len(group) for group in transactions) == transaction_size
    assert [item for group in transactions for item in group] == items
