"""Workspace snapshot CRUD.

Append-only — no update, no delete. The workspace arrow history is a
log; rewriting history would defeat the point (two chats stepping
through the same sequence).

Access is gated by project-level access to the workspace the snapshot
belongs to. We resolve the project from ``workspace_kind`` +
``workspace_id`` at both write and read time so a caller cannot drop
a snapshot onto a workspace they can't see.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.db.lock_contention import is_lock_contention
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.core.registry import get_workspace_module_by_kind
from backend.models.communications.conversations import WORKSPACE_KINDS, WorkspaceKind
from backend.models.workspaces.snapshots import (
    WorkspaceSnapshot,
    WorkspaceSnapshotCreate,
    WorkspaceSnapshotRead,
)

router = APIRouter(prefix="/workspace-snapshots", tags=["workspace-snapshots"])
logger = logging.getLogger(__name__)

# Saving a snapshot fires the access-history trigger, which takes a per-project
# advisory lock after the row exists. A concurrent project writer can close a
# deadlock cycle with it, and Postgres then aborts one side. The insert has no other
# effects, so a fresh transaction is always safe to try again.
_INSERT_ATTEMPTS = 3

MAX_LIMIT = 500
DEFAULT_LIMIT = 100


def _validate_state_against_schema(
    workspace_kind: WorkspaceKind,
    state: dict,
) -> None:
    """Log a warning if the snapshot state doesn't fit the workspace's
    declared :class:`WorkspaceModule.state_schema`.

    Today's schemas are permissive (``extra="allow"``) so this only
    catches outright shape errors — none observed in production. The
    real value is the soak window: once warnings stop appearing for a
    workspace kind, the schema can be tightened to ``extra="forbid"``
    and validation flipped from log-only to reject. Until then, a
    schema mismatch must NOT block the write — losing the snapshot
    breaks back-arrow navigation in the UI.
    """
    module = get_workspace_module_by_kind(workspace_kind)
    if module is None:
        return
    try:
        module.state_schema.model_validate(state)
    except Exception as err:
        logger.warning(
            "WorkspaceSnapshot.state failed schema validation for kind=%s: %s",
            workspace_kind,
            err,
        )


def _resolve_workspace_project(
    s: Session,
    kind: WorkspaceKind,
    workspace_id: uuid.UUID,
    user: AuthUser,
) -> uuid.UUID:
    """Load the target row, verify project access, return project_id.

    Dispatches to the per-workspace ``project_resolver`` registered on
    the workspace module. Each module's resolver loads its model row,
    raises 404 if missing, calls ``verify_project_access``, runs any
    post-access check (e.g. publication's personal-visibility gate),
    and returns the row's ``project_id``.
    """
    module = get_workspace_module_by_kind(kind)
    if module is None:
        raise HTTPException(status_code=422, detail=f"Unknown workspace kind: {kind}")
    return module.project_resolver(s, workspace_id, user)


@router.post(
    "",
    response_model=WorkspaceSnapshotRead,
    status_code=status.HTTP_201_CREATED,
)
def create_snapshot(
    body: WorkspaceSnapshotCreate,
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceSnapshotRead:
    if body.workspace_kind not in WORKSPACE_KINDS:
        raise HTTPException(status_code=422, detail="Invalid workspace_kind")

    _validate_state_against_schema(body.workspace_kind, body.state)

    for attempt in range(1, _INSERT_ATTEMPTS):
        try:
            return _insert_snapshot(body, user)
        except OperationalError as exc:
            if not is_lock_contention(exc):
                raise
            logger.warning(
                "workspace snapshot insert lost a lock race; retrying",
                extra={"attempt": attempt, "workspace_id": str(body.workspace_id)},
            )
    return _insert_snapshot(body, user)


def _insert_snapshot(body: WorkspaceSnapshotCreate, user: AuthUser) -> WorkspaceSnapshotRead:
    with get_session() as s:
        project_id = _resolve_workspace_project(
            s,
            body.workspace_kind,
            body.workspace_id,
            user,
        )
        row = WorkspaceSnapshot(
            project_id=project_id,
            workspace_kind=body.workspace_kind,
            workspace_id=body.workspace_id,
            state=body.state,
            conversation_id=body.conversation_id,
            message_id=body.message_id,
            created_by=parse_actor(user),
            project_branch_id=current_project_branch_id(),
        )
        s.add(row)
        s.commit()
        s.refresh(row)
        return WorkspaceSnapshotRead.model_validate(row, from_attributes=True)


@router.get("", response_model=list[WorkspaceSnapshotRead])
def list_snapshots(
    workspace_kind: WorkspaceKind = Query(...),
    workspace_id: uuid.UUID = Query(...),
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    cursor: Optional[str] = Query(
        default=None,
        description="created_at cutoff (ISO-8601); rows older than this are returned.",
    ),
    user: AuthUser = Depends(get_current_user),
) -> list[WorkspaceSnapshotRead]:
    if workspace_kind not in WORKSPACE_KINDS:
        raise HTTPException(status_code=422, detail="Invalid workspace_kind")

    with get_session() as s:
        _resolve_workspace_project(s, workspace_kind, workspace_id, user)
        stmt = (
            select(WorkspaceSnapshot)
            .where(WorkspaceSnapshot.workspace_kind == workspace_kind)
            .where(WorkspaceSnapshot.workspace_id == workspace_id)
            .where(exact_branch_scope_clause(WorkspaceSnapshot))
        )
        if cursor is not None:
            try:
                cutoff = datetime.fromisoformat(cursor)
            except ValueError as err:
                raise HTTPException(status_code=422, detail="Invalid cursor") from err
            stmt = stmt.where(WorkspaceSnapshot.created_at < cutoff)
        stmt = stmt.order_by(col(WorkspaceSnapshot.created_at).desc()).limit(limit)
        rows = list(s.exec(stmt).all())
        # Return oldest-first so the UI treats the list as a
        # chronological history (index 0 = earliest). Arrow nav walks
        # forward from there.
        return [
            WorkspaceSnapshotRead.model_validate(r, from_attributes=True) for r in reversed(rows)
        ]
