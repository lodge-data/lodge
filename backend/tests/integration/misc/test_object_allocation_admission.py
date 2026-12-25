"""Durable allocation claims cannot outlive or change their actual owning transaction."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.object_storage.transaction_allocations import ObjectAllocation
from backend.modules.permissions.data_access import work
from backend.tests.integration.tabular.test_table_destination_rows import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    copied_world as copied_world,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_destination_rows import world as world

pytestmark = pytest.mark.integration


def _claim_all_due(worker: Session) -> set[uuid.UUID]:
    """Every item a worker could lease now. A durable job is leased alone, oldest first."""
    claimed: set[uuid.UUID] = set()
    while items := work.claim(worker, 1000):
        claimed.update(item.id for item in items)
    return claimed


def test_only_the_live_exact_fresh_transaction_can_allocate_outputs(copied_world):
    w = copied_world
    target = uuid.uuid4()
    prefix = f"datatables/{w.f.project}/{target}/transactions/"
    with w.as_viewer() as viewer:
        allocation = ObjectAllocation(viewer.session, w.f.project, target)
        actual_xid = allocation.owner_transaction
        # The low 32 bits and backend still match a real held lock, but an
        # asserted later epoch must never turn that lock into another owner.
        allocation.owner_transaction = str(int(actual_xid) + 2**32)
        with pytest.raises(PermissionError):
            allocation.register([prefix + "future-epoch.parquet"])
        allocation.owner_transaction = actual_xid
        allocation.register([prefix + "one.parquet"])
        with pytest.raises(PermissionError):
            allocation.register(
                [f"datatables/{w.f.project}/{uuid.uuid4()}/transactions/foreign.parquet"]
            )
        with pytest.raises(PermissionError):
            allocation.register([prefix + "../escape.parquet"])
        with pytest.raises(PermissionError):
            ObjectAllocation(viewer.session, w.f.project, w.table_id).register(
                [f"datatables/{w.f.project}/{w.table_id}/transactions/adopt.parquet"]
            )
        viewer.session.rollback()
        with pytest.raises(PermissionError):
            allocation.register([prefix + "after-rollback.parquet"])
    with Session(w.owner_engine) as session:
        objects = session.scalars(
            text(
                "SELECT object_key FROM lodge_private.table_storage_objects WHERE allocation_id=:id"
            ),
            {"id": allocation.id},
        ).all()
        assert objects == [prefix + "one.parquet"]


def test_expired_recovery_lease_waits_for_the_actual_sql_owner(copied_world, monkeypatch):
    from backend.tests.integration.tabular.test_table_row_rule_backfill import system

    w = copied_world
    target = uuid.uuid4()
    with w.as_viewer() as viewer:
        allocation = ObjectAllocation(viewer.session, w.f.project, target)
        allocation.register([f"datatables/{w.f.project}/{target}/transactions/pending.parquet"])
        with Session(w.owner_engine) as control:
            control.execute(
                text("UPDATE access_work SET lease_until=now()-interval '1 second' WHERE id=:id"),
                {"id": allocation.id},
            )
            control.commit()
            ordinary = uuid.uuid4()
            control.execute(
                text(
                    "INSERT INTO access_work(id,tenant_id,project_id,kind,status,payload,"
                    "lease_until) SELECT :ordinary,tenant_id,project_id,'rule_preview','running',"
                    "'{}'::jsonb,now()-interval '1 second' FROM access_work WHERE id=:id"
                ),
                {"id": allocation.id, "ordinary": ordinary},
            )
            control.commit()
        with system(monkeypatch), Session(w.owner_engine) as worker:
            claimed = _claim_all_due(worker)
            assert allocation.id not in claimed
            assert ordinary in claimed
            worker.commit()
        # Registration remains available while the owner is still producing
        # bytes, even after the recovery lease's original expiry.
        allocation.register([f"datatables/{w.f.project}/{target}/transactions/second.parquet"])
        viewer.session.rollback()
    with system(monkeypatch), Session(w.owner_engine) as worker:
        assert allocation.id in _claim_all_due(worker)
        worker.commit()


def test_reused_low_xid_and_backend_do_not_hide_expired_recovery(copied_world, monkeypatch):
    from backend.tests.integration.tabular.test_table_row_rule_backfill import system

    w = copied_world
    target = uuid.uuid4()
    with w.as_viewer() as viewer:
        allocation = ObjectAllocation(viewer.session, w.f.project, target)
        allocation.register([f"datatables/{w.f.project}/{target}/transactions/pending.parquet"])
        with Session(w.owner_engine) as control:
            control.execute(
                text(
                    "UPDATE access_work SET lease_until=now()-interval '1 second',payload="
                    "jsonb_set(payload,'{owner_transaction}',to_jsonb(CAST(:future AS text))) "
                    "WHERE id=:id"
                ),
                {"id": allocation.id, "future": str(int(allocation.owner_transaction) + 2**32)},
            )
            control.commit()
        with system(monkeypatch), Session(w.owner_engine) as worker:
            assert allocation.id in _claim_all_due(worker)
            worker.commit()
        viewer.session.rollback()


def test_another_active_full_transaction_does_not_exclude_a_valid_owner(copied_world):
    w = copied_world
    with Session(w.owner_engine) as earlier:
        earlier.scalar(text("SELECT pg_current_xact_id()"))
        with w.as_viewer() as viewer:
            target = uuid.uuid4()
            allocation = ObjectAllocation(viewer.session, w.f.project, target)
            allocation.register([f"datatables/{w.f.project}/{target}/transactions/pending.parquet"])
            viewer.session.rollback()
        earlier.rollback()


def test_older_claim_transaction_keeps_a_newer_live_allocation_unclaimed(copied_world, monkeypatch):
    from backend.tests.integration.tabular.test_table_row_rule_backfill import system

    w = copied_world
    with Session(w.owner_engine) as worker:
        claim_xid = int(worker.scalar(text("SELECT pg_current_xact_id()::text")))
        with w.as_viewer() as viewer:
            target = uuid.uuid4()
            allocation = ObjectAllocation(viewer.session, w.f.project, target)
            assert int(allocation.owner_transaction) > claim_xid
            allocation.register([f"datatables/{w.f.project}/{target}/transactions/pending.parquet"])
            with Session(w.owner_engine) as control:
                control.execute(
                    text(
                        "UPDATE access_work SET lease_until=now()-interval '1 second' WHERE id=:id"
                    ),
                    {"id": allocation.id},
                )
                control.commit()
            with system(monkeypatch):
                assert allocation.id not in _claim_all_due(worker)
            worker.commit()
            viewer.session.rollback()
        with system(monkeypatch):
            assert allocation.id in _claim_all_due(worker)
        worker.commit()
