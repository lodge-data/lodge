"""Branch-safe row locking for app workspace mutations."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.workspaces.app import AppWorkspace


def lock_visible_app_workspace(
    session: Session,
    workspace_id: uuid.UUID,
) -> AppWorkspace | None:
    """Lock only the app row currently visible for a caller-resolved id."""

    visible = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
    if visible is None:
        return None
    return session.exec(
        select(AppWorkspace)
        .where(col(AppWorkspace.id) == visible.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()


__all__ = ["lock_visible_app_workspace"]
