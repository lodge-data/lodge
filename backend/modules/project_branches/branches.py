"""Project branch change ledger, checks, and lifecycle primitives."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from backend.core.ontology.branch_change_tracking import (
    branch_ledger_write,
    preserved_before_fingerprint,
    preserved_change_details,
    preserved_change_type,
)
from backend.core.ontology.branch_scope import current_project_branch_id, remember_branch_change
from backend.models.project_branches import (
    BRANCH_RUN_STATUSES,
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.modules.project_branches.branch_change_queries import (
    CHANGE_STATES,
    count_branch_changes,
    count_branch_changes_capped,
    list_branch_changes,
    set_change_staged,
    stage_changes,
    summarize_branch_changes,
)
from backend.modules.project_branches.branch_change_serialization import (
    change_fingerprint,
    content_fingerprint,
)
from backend.modules.project_branches.branch_change_serialization import (
    json_safe as _json_safe,
)
from backend.modules.project_branches.branch_commit_bulk import (
    commit_staged_changes,
    latest_commit,
)
from backend.modules.project_branches.branch_revert_inline import revert_committed_changes
from backend.modules.project_branches.branch_runs import (
    enqueue_branch_run,
    request_branch_run_cancel,
)
from backend.modules.project_branches.commit_tree import commit_entry_counts, commit_tree
from backend.modules.project_branches.stage_state import reset_on_write_values

ACTIVE_BRANCH_STATUSES = frozenset({"active"})
#: Derived from the run kind's vocabulary rather than restated. A literal
#: missing from this set is a run that stops blocking enqueue, which means two
#: concurrent merges of one branch; ``stalled`` joined the vocabulary and had
#: to join this set in the same change.
ACTIVE_RUN_STATUSES = frozenset(BRANCH_RUN_STATUSES.active)


def current_branch(
    session: Session,
    *,
    project_id: uuid.UUID | None = None,
) -> ProjectBranch | None:
    branch_id = current_project_branch_id()
    if branch_id is None:
        return None
    branch = session.get(ProjectBranch, branch_id)
    if branch is None or branch.archived_at is not None:
        return None
    if project_id is not None and branch.project_id != project_id:
        raise ValueError("the selected project branch belongs to another project")
    if branch.status != "active":
        raise ValueError("reopen the project branch before making changes")
    return branch


def record_branch_change(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    resource_kind: str,
    resource_id: uuid.UUID,
    logical_resource_id: uuid.UUID | None = None,
    display_name: str,
    change_type: str = "created",
    summary: str | None = None,
    details: Mapping[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
    row_fingerprint: str | None = None,
) -> ProjectBranchChange | None:
    """Upsert one change when an ambient project branch is active."""

    branch_id = current_project_branch_id()
    if branch_id is None:
        return None
    branch = session.get(ProjectBranch, branch_id)
    if branch is None or branch.project_id != project_id or branch.archived_at is not None:
        raise ValueError("the selected project branch is unavailable")
    if branch.status != "active":
        raise ValueError("reopen the project branch before making changes")
    payload = _json_safe(dict(details or {}))
    if row_fingerprint is not None:
        payload["row_fingerprint"] = row_fingerprint
    fingerprint = change_fingerprint(payload, change_type=change_type)
    remember_branch_change(session, resource_kind, resource_id)
    statement = insert(ProjectBranchChange).values(
        tenant_id=tenant_id,
        project_id=project_id,
        branch_id=branch_id,
        resource_kind=resource_kind,
        resource_id=resource_id,
        logical_resource_id=logical_resource_id or resource_id,
        display_name=display_name[:512],
        change_type=change_type,
        summary=summary,
        before_fingerprint=payload.get("base_fingerprint"),
        after_fingerprint=fingerprint,
        details=payload,
        created_by=actor_id,
    )
    upsert = statement.on_conflict_do_update(
        constraint="uq_project_branch_change_resource",
        set_={
            "display_name": display_name[:512],
            "change_type": preserved_change_type(statement),
            "logical_resource_id": logical_resource_id or resource_id,
            "summary": summary,
            "before_fingerprint": preserved_before_fingerprint(statement),
            "after_fingerprint": fingerprint,
            **reset_on_write_values(),
            "details": preserved_change_details(statement),
            "updated_at": datetime.now(timezone.utc),
        },
    ).returning(getattr(ProjectBranchChange, "id"))
    with branch_ledger_write(
        session, project_id, tenant_id, branch_id, [(resource_kind, resource_id)]
    ):
        change_id = session.exec(upsert).one()
    return session.get(ProjectBranchChange, change_id)


# One statement per this many change rows. Multi-row VALUES with ~12 columns
# stays well under statement-size limits at this size, and one round trip
# per 1,000 replaces 1,000.
_BULK_CHANGE_CHUNK = 1_000


def record_branch_changes_bulk(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rows: Sequence[Mapping[str, Any]],
    actor_id: uuid.UUID | None = None,
) -> int:
    """Upsert MANY branch changes in chunked multi-row statements.

    ``record_branch_change`` is one INSERT round trip per resource. A 475k-
    entity materialization issued 475k of them: the change table churned to
    608MB for ~240k live rows and every branch count became a 13-second
    scan, which is what froze the branches review pane. Same validations,
    same conflict target, same overwrite semantics — expressed through
    EXCLUDED columns because the values differ per row.

    Each ``rows`` item carries ``resource_kind``, ``resource_id``,
    ``display_name``, and optionally ``logical_resource_id``,
    ``change_type``, ``summary``, ``details``.
    """
    branch_id = current_project_branch_id()
    if branch_id is None or not rows:
        return 0
    branch = session.get(ProjectBranch, branch_id)
    if branch is None or branch.project_id != project_id or branch.archived_at is not None:
        raise ValueError("the selected project branch is unavailable")
    if branch.status != "active":
        raise ValueError("reopen the project branch before making changes")
    now = datetime.now(timezone.utc)
    values: list[dict[str, Any]] = []
    for row in rows:
        payload = _json_safe(dict(row.get("details") or {}))
        resource_kind = str(row["resource_kind"])
        resource_id = row["resource_id"]
        remember_branch_change(session, resource_kind, resource_id)
        change_type = str(row.get("change_type") or "created")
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
                "logical_resource_id": row.get("logical_resource_id") or resource_id,
                "display_name": str(row["display_name"])[:512],
                "change_type": change_type,
                "summary": row.get("summary"),
                "before_fingerprint": payload.get("base_fingerprint"),
                "after_fingerprint": change_fingerprint(payload, change_type=change_type),
                "details": payload,
                "created_by": actor_id,
            }
        )
    for start in range(0, len(values), _BULK_CHANGE_CHUNK):
        batch = values[start : start + _BULK_CHANGE_CHUNK]
        statement = insert(ProjectBranchChange).values(batch)
        statement = statement.on_conflict_do_update(
            constraint="uq_project_branch_change_resource",
            set_={
                "display_name": statement.excluded.display_name,
                "change_type": preserved_change_type(statement),
                "logical_resource_id": statement.excluded.logical_resource_id,
                "summary": statement.excluded.summary,
                "before_fingerprint": preserved_before_fingerprint(statement),
                "after_fingerprint": statement.excluded.after_fingerprint,
                **reset_on_write_values(),
                "details": preserved_change_details(statement),
                "updated_at": now,
            },
        )
        with branch_ledger_write(
            session,
            project_id,
            tenant_id,
            branch_id,
            ((row["resource_kind"], row["resource_id"]) for row in batch),
        ):
            session.execute(statement)
    return len(values)


def list_branch_commits(
    session: Session,
    branch: ProjectBranch,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> list[ProjectBranchCommit]:
    """``git log``: newest first."""

    statement = (
        select(ProjectBranchCommit)
        .where(ProjectBranchCommit.branch_id == branch.id)
        .order_by(col(ProjectBranchCommit.seq).desc())
    )
    if offset:
        statement = statement.offset(offset)
    if limit is not None:
        statement = statement.limit(limit)
    return list(session.exec(statement).all())


def count_branch_commits(session: Session, branch: ProjectBranch) -> int:
    return int(
        session.exec(
            select(func.count())
            .select_from(ProjectBranchCommit)
            .where(ProjectBranchCommit.branch_id == branch.id)
        ).one()
    )


def latest_branch_commit(
    session: Session,
    branch: ProjectBranch,
) -> ProjectBranchCommit | None:
    return latest_commit(session, branch.id)


def list_commit_entries(
    session: Session,
    commit: ProjectBranchCommit,
) -> list[ProjectBranchCommitEntry]:
    return sorted(
        commit_tree(session, commit),
        key=lambda entry: (entry.resource_kind, entry.display_name),
    )


__all__ = [
    "ACTIVE_BRANCH_STATUSES",
    "ACTIVE_RUN_STATUSES",
    "CHANGE_STATES",
    "commit_entry_counts",
    "commit_staged_changes",
    "content_fingerprint",
    "count_branch_changes",
    "count_branch_changes_capped",
    "count_branch_commits",
    "current_branch",
    "enqueue_branch_run",
    "latest_branch_commit",
    "list_branch_changes",
    "list_branch_commits",
    "list_commit_entries",
    "record_branch_change",
    "request_branch_run_cancel",
    "revert_committed_changes",
    "set_change_staged",
    "stage_changes",
    "summarize_branch_changes",
]
