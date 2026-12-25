"""Delete only unreferenced table objects after a durable deletion tombstone."""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.work import WorkItem
from backend.workers.access_context import require_system_access


class CleanupStopped(RuntimeError):
    """Cooperative cancellation between catalog file deletions."""


class ReferencesIncomplete(RuntimeError):
    """Existing rows are not all captured yet, so "unreferenced" is not knowable."""


def references_complete(session: Session) -> bool:
    """Whether every existing source row's storage references are captured.

    Migration 0715 marks this when it backfills inline. Where the backfill was
    too large to run there, deletion must wait: an object can look unreferenced
    only because the row that uses it has not been captured yet.
    """
    return bool(
        session.scalar(
            text(
                "SELECT coalesce((SELECT complete FROM "
                "lodge_private.table_storage_backfill_state), false)"
            )
        )
    )


def _job_keys(session: Session, project: uuid.UUID, job: uuid.UUID) -> Iterator[str]:
    after = None
    while True:
        page = session.scalars(
            text(
                "SELECT object_key FROM lodge_private.table_storage_cleanup_items "
                "WHERE job_id=:job AND project_id=:p "
                "AND (CAST(:after AS text) IS NULL OR object_key>:after) "
                "ORDER BY object_key LIMIT 256"
            ),
            {"job": job, "p": project, "after": after},
        ).all()
        if not page:
            return
        yield from page
        after = page[-1]


def _claim_object(session: Session, project: uuid.UUID, key: str) -> dict[str, Any] | None:
    # Exclusive: waits for every writer still referencing this project's storage.
    session.execute(text("SELECT lodge_private.table_storage_cleanup_lock(:p)"), {"p": project})
    item = (
        session.execute(
            text(
                "SELECT * FROM lodge_private.table_storage_objects "
                "WHERE project_id=:p AND object_key=:key FOR UPDATE"
            ),
            {"p": project, "key": key},
        )
        .mappings()
        .one()
    )
    if item["state"] == "deleted":
        return dict(item)
    retained = session.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_references "
            "WHERE project_id=:p AND object_key=:key)"
        ),
        {"p": project, "key": key},
    )
    if retained or not item["cleanup_candidate"]:
        return None
    session.execute(
        text(
            "UPDATE lodge_private.table_storage_objects SET state='deleting',"
            "deletion_started_at=coalesce(deletion_started_at,now()) "
            "WHERE project_id=:p AND object_key=:key"
        ),
        {"p": project, "key": key},
    )
    return {**item, "state": "deleting"}


def run_table_storage_cleanup(
    session: Session, item: WorkItem, progress: Progress
) -> dict[str, Any]:
    require_system_access()
    if item.project_id is None or progress.fence is None:
        raise PermissionError("Table cleanup requires its exact project and worker lease")
    if not references_complete(session):
        raise ReferencesIncomplete(
            "Storage cleanup is unavailable until every existing table version's "
            "storage references are captured"
        )
    storage_project = uuid.UUID(item.payload.get("storage_project_id", str(item.project_id)))
    if not progress.fence():
        return {"cancelled": True, "deleted": 0, "retained": 0}
    allocation = item.payload.get("allocation_id")
    if allocation is not None:
        while not session.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:id,7191))"),
            {"id": str(allocation)},
        ):
            if not progress.report(0):
                return {"cancelled": True, "deleted": 0, "retained": 0}
            session.commit()
            time.sleep(0.2)
    total = session.scalar(
        text(
            "SELECT count(*) FROM lodge_private.table_storage_cleanup_items "
            "WHERE job_id=:job AND project_id=:p"
        ),
        {"job": item.id, "p": storage_project},
    )
    session.execute(
        text("UPDATE access_work SET total=:total WHERE id=:id"),
        {"id": item.id, "total": total},
    )
    session.commit()
    deleted = retained = 0
    for index, key in enumerate(_job_keys(session, storage_project, item.id)):
        if not progress.fence():
            return {"cancelled": True, "deleted": deleted, "retained": retained}
        obj = _claim_object(session, storage_project, key)
        # Persisting the tombstone before external I/O prevents a crashed worker
        # from allowing a new reference to bytes it may already have deleted.
        session.commit()
        if obj is None:
            retained += 1
            outcome = "retained"
        else:
            if not progress.report(index):
                return {"cancelled": True, "deleted": deleted, "retained": retained}
            session.commit()
            if obj["state"] != "deleted":
                with project_storage_scope(obj["tenant_id"], obj["project_id"]):
                    if obj["storage_kind"] == "iceberg_catalog":
                        from backend.core.tables.iceberg.writer import drop_datatable_table

                        table = DataTable.model_construct(
                            id=obj["producer_table_id"],
                            project_id=obj["project_id"],
                            tenant_id=obj["tenant_id"],
                        )

                        def checkpoint():
                            if not progress.report(index):
                                raise CleanupStopped()
                            session.commit()

                        try:
                            drop_datatable_table(table, strict=True, checkpoint=checkpoint)
                        except CleanupStopped:
                            return {"cancelled": True, "deleted": deleted, "retained": retained}
                    elif obj["storage_kind"] == "iceberg_file":
                        from backend.modules.object_storage.allocated_cleanup import (
                            delete_allocated_warehouse_object,
                        )

                        if not delete_allocated_warehouse_object(session, obj):
                            session.execute(
                                text(
                                    "UPDATE lodge_private.table_storage_objects SET state='active' "
                                    "WHERE project_id=:p AND object_key=:key"
                                ),
                                {"p": storage_project, "key": key},
                            )
                            session.execute(
                                text(
                                    "UPDATE lodge_private.table_storage_cleanup_items "
                                    "SET outcome='retained' "
                                    "WHERE job_id=:job AND object_key=:key"
                                ),
                                {"job": item.id, "key": key},
                            )
                            session.commit()
                            retained += 1
                            if not progress.step(index + 1):
                                return {"cancelled": True, "deleted": deleted, "retained": retained}
                            continue
                    else:
                        from backend.modules.object_storage.factory import get_object_storage

                        storage = get_object_storage()
                        storage.delete(key)
            if not progress.fence():
                return {"cancelled": True, "deleted": deleted, "retained": retained}
            session.execute(
                text(
                    "UPDATE lodge_private.table_storage_objects "
                    "SET state='deleted',deleted_at=now() "
                    "WHERE project_id=:p AND object_key=:key AND state='deleting'"
                ),
                {"p": storage_project, "key": key},
            )
            deleted += 1
            outcome = "deleted"
        if not progress.fence():
            return {"cancelled": True, "deleted": deleted, "retained": retained}
        session.execute(
            text(
                "UPDATE lodge_private.table_storage_cleanup_items SET outcome=:outcome "
                "WHERE job_id=:job AND object_key=:key"
            ),
            {"outcome": outcome, "job": item.id, "key": key},
        )
        if not progress.step(index + 1):
            return {"cancelled": True, "deleted": deleted, "retained": retained}
    return {"deleted": deleted, "retained": retained}
