"""Run queued cleanup in real sessions or the isolated savepoint parity harness."""

import os
from contextlib import ExitStack

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.table_storage_cleanup import run_table_storage_cleanup
from backend.tests.support.database_roles import owner_role
from backend.workers import access_context


def drain_table_cleanup(owner_engine, project_id, table_id, monkeypatch, *, harness_session=None):
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    totals = {"deleted": 0, "retained": 0}
    with ExitStack() as stack:
        stack.enter_context(principal_scope(None))
        stack.enter_context(access_context.scheduler_access_scope())
        if harness_session is None:
            session = stack.enter_context(Session(owner_engine))
        else:
            # This legacy fixture never commits its outer transaction. Force
            # deferred triggers explicitly; real-commit/crash evidence lives in
            # the dedicated native integration fixtures.
            session = harness_session
            stack.enter_context(owner_role(session))
            session.execute(
                text("SET CONSTRAINTS lodge_private.lodge_table_storage_cleanup IMMEDIATE")
            )
        items = work.claim(session, 1000)
        session.commit()
        for item in items:
            if (
                item.kind != "storage_cleanup"
                or item.project_id != project_id
                or item.payload.get("table_id") != str(table_id)
            ):
                continue
            progress = Progress(
                lambda n: work.heartbeat(session, item, processed=n, cursor=None),
                session.commit,
                lambda: work.publication_fence(session, item),
                item.requested_by,
            )
            result = run_table_storage_cleanup(session, item, progress)
            assert not result.get("cancelled")
            work.finish(session, item, result)
            session.commit()
            for key in totals:
                totals[key] += result[key]
        if harness_session is not None:
            session.execute(
                text("SET CONSTRAINTS lodge_private.lodge_table_storage_cleanup DEFERRED")
            )
    return totals


def remove_table_history(owner_engine, table_id, *, harness_session=None):
    with ExitStack() as stack:
        if harness_session is None:
            connection = stack.enter_context(owner_engine.begin())
        else:
            connection = harness_session
            stack.enter_context(owner_role(connection))
        for relation in ("asset_materializations", "asset_versions"):
            connection.execute(
                text(f"DELETE FROM {relation} WHERE asset_kind='datatable' AND asset_id=:id"),
                {"id": table_id},
            )
