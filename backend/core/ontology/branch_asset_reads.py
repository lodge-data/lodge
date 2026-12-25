"""Resolve asset metadata IDs in the selected project branch."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.project_branches import ProjectBranchChange


def resolve_asset_metadata(
    session: Session, model: Any, resource_kind: str, resource_id: uuid.UUID
) -> tuple[Any, uuid.UUID] | None:
    """Return the selected version and logical ID, with row security in force.

    This is for metadata reads only. Never use it to select a write target: a
    working-copy ID from another scope must not silently redirect a mutation.
    """
    original = session.exec(
        select(model)
        .where(col(model.id) == resource_id)
        .execution_options(include_all_project_branches=True)
    ).first()
    if original is None or original.project_id is None:
        return None
    logical_id = session.exec(
        select(col(ProjectBranchChange.logical_resource_id))
        .where(
            ProjectBranchChange.project_id == original.project_id,
            ProjectBranchChange.tenant_id == original.tenant_id,
            ProjectBranchChange.resource_kind == resource_kind,
            ProjectBranchChange.resource_id == resource_id,
        )
        .execution_options(include_all_project_branches=True)
    ).first() or resource_id
    row = visible_scoped_row_or_none(session, model, logical_id)
    if row is None or row.project_id != original.project_id or row.tenant_id != original.tenant_id:
        return None
    return row, logical_id
