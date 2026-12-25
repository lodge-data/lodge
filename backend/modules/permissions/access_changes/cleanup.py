"""Finish key and dimension deletes that waited for rule removals.

An approved or reverted change can remove a rule and the key it used in one
step. Records keep the key until the worker has reprocessed them, so the key
delete waits here. Once the project has no rule work outstanding, the worker
deletes what was waiting. Anything still in use then is reported on the change
instead of being retried forever.

Past record access is kept in ``access_tuples``, and the database refuses to
delete a key any of them name. Such a key is left in the vocabulary, granting
nothing, and the change says so in plain English.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.access.change_sets import AccessChangeSet
from backend.modules.permissions.access_changes import operations as ops
from backend.modules.permissions.data_access import vocabulary
from backend.modules.permissions.data_access.dimension_names import (
    dimension_in_project,
    key_in_project,
)

logger = logging.getLogger(__name__)


def _rules_settled(session: Session, project_id: uuid.UUID) -> bool:
    return not session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM access_rules WHERE project_id = :p "
            "AND applied_version <> version) OR EXISTS (SELECT 1 FROM "
            "lodge_private.access_dependent_scans WHERE project_id = :p) "
            "OR EXISTS (SELECT 1 FROM access_work "
            "WHERE project_id = :p AND kind IN ('rule_apply', 'rule_remove') "
            "AND status IN ('queued', 'running', 'cancelling'))"
        ),
        {"p": project_id},
    ).scalar_one()


def _leftover(session: Session, project_id: uuid.UUID, operation: ops.Operation) -> dict:
    if isinstance(operation, ops.DeleteKey):
        target = operation.key_id
    elif isinstance(operation, ops.DeleteDimension):
        target = operation.dimension_id
    else:
        raise TypeError(f"Only key and dimension deletes are deferred, not {operation.op}")
    table = "access_keys" if isinstance(operation, ops.DeleteKey) else "access_dimensions"
    reach = key_in_project if isinstance(operation, ops.DeleteKey) else dimension_in_project
    name = session.execute(
        text(f"SELECT name FROM {table} WHERE id = :id AND {reach('id', ':project')}"),
        {"id": target, "project": project_id},
    ).scalar_one_or_none()
    live = session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM access_rules WHERE project_id = :p "
            "AND position(:needle in definition::text) > 0) OR EXISTS (SELECT 1 "
            "FROM access_principal_grants WHERE project_id = :p "
            "AND (key_id = :id OR dimension_id = :id))"
        ),
        {"p": project_id, "needle": str(target), "id": target},
    ).scalar_one()
    label = f"“{name or 'Unnamed'}”"
    message = (
        f"{label} is still used by a rule or a grant, so it was kept."
        if live
        else f"{label} was kept because past record access mentions it. It gives no one access."
    )
    return {"op": operation.op, "id": str(target), "in_use": live, "message": message}


def _delete(session: Session, project_id: uuid.UUID, operation: ops.Operation) -> None:
    if isinstance(operation, ops.DeleteKey):
        vocabulary.delete_key(session, project_id, operation.dimension_id, operation.key_id)
    elif isinstance(operation, ops.DeleteDimension):
        vocabulary.delete_dimension(session, project_id, operation.dimension_id)
    else:
        raise ValueError(f"{operation.op} is not a deferred delete")


def finish_cleanups(open_session: Callable[[], Session]) -> int:
    """Run waiting deletes for every project whose rules have settled; returns changes finished."""
    finished = 0
    with open_session() as session:
        waiting = list(
            session.scalars(
                select(AccessChangeSet.id).where(col(AccessChangeSet.pending_cleanup).is_not(None))
            )
        )
    for change_id in waiting:
        with open_session() as session:
            row = session.get(AccessChangeSet, change_id, with_for_update={"skip_locked": True})
            if row is None or not row.pending_cleanup:
                continue
            if not _rules_settled(session, row.project_id):
                continue
            leftovers: list[dict] = []
            for operation in ops.load(row.pending_cleanup):
                try:
                    _delete(session, row.project_id, operation)
                except vocabulary.VocabularyNotFound:
                    continue
                except vocabulary.VocabularyInUse:
                    leftovers.append(_leftover(session, row.project_id, operation))
            row.pending_cleanup = None
            if leftovers:
                row.applied_result = {**(row.applied_result or {}), "cleanup_left": leftovers}
                logger.warning("Access change %s left vocabulary in use: %s", change_id, leftovers)
            session.add(row)
            session.commit()
            finished += 1
    return finished
