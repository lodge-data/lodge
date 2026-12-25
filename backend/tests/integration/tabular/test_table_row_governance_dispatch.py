"""Queued raw-row jobs retain their real initiating person at the worker call site."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.governance_worker import drain
from backend.modules.permissions.data_access.table_row_review import enqueue_table_row_review
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    save_rule,
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)


@pytest.mark.parametrize("kind", ["rule_apply", "input_approve"])
def test_actual_worker_dispatch_restores_persisted_raw_row_initiator(world, monkeypatch, kind):
    w = world
    actor = uuid.UUID(w.f.principal.principal_id)
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Queued row review")
        old_head = session.get(DataTable, w.table_id).live_transaction_id
        if kind == "rule_apply":
            job = work.enqueue_rule_change(
                session, w.f.project, rule.id, "rule_apply", actor, "classification"
            )
            session.commit()
    if kind == "input_approve":
        with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
            queued = enqueue_table_row_review(
                session,
                w.f.project,
                w.table_id,
                old_head,
                actor,
                rule_id=rule.id,
                expected_rule_version=1,
            )
            job = queued["id"]
            session.commit()
    with system(monkeypatch):
        assert drain(lambda: Session(w.owner_engine), max_batches=2) > 0
    with Session(w.owner_engine) as session:
        status, result, initiator = session.execute(
            text("SELECT status,result,requested_by FROM access_work WHERE id=:id"), {"id": job}
        ).one()
        assert status == "succeeded", (
            session.execute(
                text(
                    "SELECT error_text FROM lodge_private.access_work_diagnostics WHERE work_id=:id"
                ),
                {"id": job},
            )
            .scalars()
            .all()
        )
        assert initiator == actor
        assert result["scanned"] == 10
        assert session.get(DataTable, w.table_id).live_transaction_id != old_head
