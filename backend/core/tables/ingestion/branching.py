"""Project-branch boundaries for structured table ingestion."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by
from backend.models.tables.data_tables import DataTable

if TYPE_CHECKING:
    from backend.models.project_branches import ProjectBranch


def branch_for_table_write(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> ProjectBranch | None:
    from backend.modules.project_branches.branches import current_branch

    return current_branch(session, project_id=project_id)


def visible_table_or_none(
    session: Session,
    table_id: uuid.UUID,
) -> DataTable | None:
    """Return a DataTable only when it is visible in the active branch scope."""

    return visible_scoped_row_or_none(session, DataTable, table_id)


def branch_scoped_physical_name(display_name: str) -> str:
    """Namespace a derived table's physical name by the checked-out branch.

    ``pg_table_name`` is globally unique, so a branch that re-materializes an
    inherited transform output cannot reuse Main's relation name. The suffix
    matches the one ``require_branch_owned_table`` hands to its copy, so the
    working copy and the executor that rewrites it agree on one name.
    """

    from backend.core.ontology.branch_scope import current_project_branch_id

    branch_id = current_project_branch_id()
    if branch_id is None:
        return display_name
    return f"{display_name}_{branch_id.hex[:12]}"


def require_branch_owned_table(
    session: Session,
    branch: ProjectBranch | None,
    table: DataTable,
    *,
    action: str,
) -> DataTable:
    """Return a fully independent branch snapshot on first mutation."""

    if branch is None or is_owned_by(table, branch.id):
        return table
    if not is_main_owned(table):
        raise ValueError(f"cannot {action}: table belongs to another project branch")

    from backend.core.tables.ingestion.branch_snapshot import create_branch_snapshot

    return create_branch_snapshot(session, branch, table)


def record_table_change(
    session: Session,
    *,
    branch: ProjectBranch | None,
    table: DataTable,
    change_type: str,
) -> None:
    if branch is None:
        return
    from backend.modules.project_branches.copy_on_write import record_working_copy_change

    record_working_copy_change(
        session,
        table,
        resource_kind="datatable",
        display_name=table.display_name,
        change_type=change_type,
        details={
            "row_count": table.row_count,
            "columns": [column.get("name") for column in table.columns if isinstance(column, dict)],
        },
    )


__all__ = [
    "branch_for_table_write",
    "branch_scoped_physical_name",
    "record_table_change",
    "require_branch_owned_table",
    "visible_table_or_none",
]
