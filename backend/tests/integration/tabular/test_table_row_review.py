"""A raw-row review is bound to its source, rule, initiator and live worker lease."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.rule_store import RuleConflict
from backend.modules.permissions.data_access.table_row_review import (
    approve_table_rows,
    enqueue_table_row_review,
)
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

pytestmark = pytest.mark.integration


def queued(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Exact raw review")
        source = session.get(DataTable, w.table_id).live_transaction_id
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        job = enqueue_table_row_review(
            session,
            w.f.project,
            w.table_id,
            source,
            uuid.UUID(w.f.principal.principal_id),
            rule_id=rule.id,
            expected_rule_version=rule.version,
        )
        session.commit()
    return rule, source, job


def claim(session, identifier):
    item = next(item for item in work.claim(session, 1000) if item.id == identifier)
    session.commit()
    return item


def progress(session, item):
    return Progress(
        lambda n: work.heartbeat(session, item, processed=n, cursor=None),
        session.commit,
        lambda: work.publication_fence(session, item),
        item.requested_by,
    )


def test_runtime_enqueues_and_owner_worker_publishes_exact_review(world, monkeypatch):
    w = world
    rule, source, job = queued(w, monkeypatch)
    with system(monkeypatch), Session(w.owner_engine) as session:
        item = claim(session, job["id"])
        result = approve_table_rows(session, item, progress(session, item))
        assert result == {"scanned": 10, "tables": 1, "approved": True}
        work.finish(session, item, result)
        session.commit()
        table = session.get(DataTable, w.table_id)
        assert table.live_transaction_id != source
        reviewed = session.execute(
            text(
                "SELECT completed_transaction_id,rule_version,actor_id FROM "
                "lodge_private.table_row_reviews WHERE job_id=:id"
            ),
            {"id": job["id"]},
        ).one()
        assert reviewed.completed_transaction_id == table.live_transaction_id
        assert reviewed.rule_version == rule.version
        assert str(reviewed.actor_id) == w.f.principal.principal_id
        assert work.get_job(session, w.f.project, job["id"])["status"] == "succeeded"


@pytest.mark.parametrize("change", ["source", "rule", "cancel", "actor"])
def test_changed_or_cancelled_review_never_publishes(world, monkeypatch, change):
    w = world
    rule, source, job = queued(w, monkeypatch)
    with system(monkeypatch), Session(w.owner_engine) as session:
        item = claim(session, job["id"])
        if change == "source":
            session.execute(
                text("UPDATE data_tables SET live_transaction_id=NULL WHERE id=:id"),
                {"id": w.table_id},
            )
        elif change == "rule":
            session.execute(
                text("UPDATE access_rules SET enabled=false WHERE id=:id"), {"id": rule.id}
            )
        elif change == "cancel":
            assert work.cancel(session, w.f.project, item.id)
        else:
            session.execute(
                text("UPDATE users SET is_active=false WHERE id=:id"),
                {"id": uuid.UUID(w.f.principal.principal_id)},
            )
        session.commit()
        if change == "cancel":
            assert approve_table_rows(session, item, progress(session, item))["cancelled"]
        else:
            with pytest.raises((RuleConflict, PermissionError)):
                approve_table_rows(session, item, progress(session, item))
            session.rollback()
        assert session.get(DataTable, w.table_id).live_transaction_id == (
            None if change == "source" else source
        )
        assert (
            session.scalar(
                text("SELECT completed_at FROM lodge_private.table_row_reviews WHERE job_id=:id"),
                {"id": item.id},
            )
            is None
        )


def test_raw_sql_cannot_enqueue_without_exact_signed_admission(world):
    w = world
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        with pytest.raises(DBAPIError) as error:
            session.scalar(
                text("SELECT lodge_request_table_row_review(:p,:t,NULL,:r,1)"),
                {"p": w.f.project, "t": w.table_id, "r": uuid.uuid4()},
            )
        assert error.value.orig.pgcode == "42501"
