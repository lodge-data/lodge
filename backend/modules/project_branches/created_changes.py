"""COPY-backed branch ledger writes for newly created resources."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any, cast

from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_values
from backend.core.ontology.branch_change_tracking import BRANCH_LEDGER_WRITER, branch_ledger_write
from backend.core.ontology.branch_scope import current_project_branch_id, remember_branch_change
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.project_branches.branch_change_serialization import (
    change_fingerprint,
)
from backend.modules.project_branches.branch_change_serialization import (
    json_safe as _json_safe,
)

_COPY_CHUNK_SIZE = 20_000
_GUARDED_COPY_CHUNK_SIZE = 1_000


def record_created_branch_changes(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rows: Sequence[Mapping[str, Any]],
    actor_id: uuid.UUID | None = None,
) -> int:
    """Insert ledger rows for resources created in the same transaction.

    This is intentionally narrower than the general upsert helper: callers
    must supply newly generated resource IDs. A duplicate is a correctness
    failure and aborts the transaction instead of spending one conflict-aware
    statement round trip per thousand generated entities or relationships.
    """

    branch_id = current_project_branch_id()
    if branch_id is None or not rows:
        return 0
    branch = session.get(ProjectBranch, branch_id)
    if branch is None or branch.project_id != project_id or branch.archived_at is not None:
        raise ValueError("the selected project branch is unavailable")
    if branch.status != "active":
        raise ValueError("reopen the project branch before making changes")

    table = cast(Any, ProjectBranchChange).__table__
    chunk_size = (
        _GUARDED_COPY_CHUNK_SIZE if BRANCH_LEDGER_WRITER in session.info else _COPY_CHUNK_SIZE
    )
    for offset in range(0, len(rows), chunk_size):
        now = utcnow()
        values: list[dict[str, Any]] = []
        for row in rows[offset : offset + chunk_size]:
            details = _json_safe(dict(row.get("details") or {}))
            resource_kind = str(row["resource_kind"])
            resource_id = row["resource_id"]
            remember_branch_change(session, resource_kind, resource_id)
            values.append(
                {
                    "id": uuid.uuid4(),
                    "created_at": now,
                    "updated_at": now,
                    "tenant_id": tenant_id,
                    "project_id": project_id,
                    "branch_id": branch_id,
                    "resource_kind": resource_kind,
                    "resource_id": resource_id,
                    "logical_resource_id": resource_id,
                    "display_name": str(row["display_name"])[:512],
                    "change_type": "created",
                    "summary": row.get("summary"),
                    "before_fingerprint": None,
                    "after_fingerprint": change_fingerprint(details, change_type="created"),
                    "committed_fingerprint": None,
                    "details": details,
                    "created_by": actor_id,
                }
            )
        with branch_ledger_write(
            session,
            project_id,
            tenant_id,
            branch_id,
            ((row["resource_kind"], row["resource_id"]) for row in values),
        ):
            copy_insert_values(session, table=table, values=values)
    return len(rows)


__all__ = ["record_created_branch_changes"]
