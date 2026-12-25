"""Write a row of any branch-scoped table with generated values.

Tests that exercise every table of a trigger family insert through SQLAlchemy
Core with this builder instead of a fixture per table. Required columns get a
distinct generated value, so natural unique keys never collide by accident.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, Table
from sqlmodel import Session, SQLModel

from backend.core.project_branches.contract_tables import MAIN_NAMESPACE_ID
from backend.models.projects.projects import Project

# Values a CHECK constraint restricts.
_OVERRIDES: dict[str, dict[str, Any]] = {
    "entity_geo_positions": {"placement_status": "missing"},
    "entity_timeseries_observations": {"value_type": "number"},
}


def generated_value(column: Any) -> Any:
    type_name = type(column.type).__name__.lower()
    if "vector" in type_name:
        return [0.0] * int(getattr(column.type, "dim", 0) or 1)
    column_type = getattr(column.type, "impl_instance", column.type)  # TypeDecorator
    # JSON reports ``object`` as its python type: it holds any JSON value.
    if isinstance(column_type, JSON):
        return {}
    try:
        python_type = column_type.python_type
    except NotImplementedError:
        python_type = str
    if python_type is uuid.UUID:
        return uuid.uuid4()
    if python_type is datetime:
        return datetime.now(timezone.utc)
    if python_type is list:
        return []
    if python_type is dict:
        return {}
    if python_type is str:
        return uuid.uuid4().hex[:8]
    return {int: 0, float: 0.5, bool: False}[python_type]


def row_values(
    table_name: str,
    project: Project,
    label: uuid.UUID | None,
    **values: Any,
) -> dict[str, Any]:
    """A row labelled ``label`` (``None`` = Main) with every required column set."""

    table: Table = SQLModel.metadata.tables[table_name]
    row: dict[str, Any] = {"project_branch_id": label}
    for column, value in (("project_id", project.id), ("tenant_id", project.tenant_id)):
        if column in table.c:
            row[column] = value
    if "branch_scope_id" in table.c:
        row["branch_scope_id"] = label or MAIN_NAMESPACE_ID
    for column in table.c:
        if column.name in row or column.nullable:
            continue
        if column.server_default is None and column.default is None:
            row[column.name] = generated_value(column)
    row.update(_OVERRIDES.get(table_name, {}))
    row.update(values)
    if "id" in table.c:
        row.setdefault("id", uuid.uuid4())
    return row


def insert_row(
    session: Session,
    table_name: str,
    project: Project,
    label: uuid.UUID | None,
    **values: Any,
) -> uuid.UUID:
    """Insert :func:`row_values`; returns the row's ``id``."""

    row = row_values(table_name, project, label, **values)
    session.execute(SQLModel.metadata.tables[table_name].insert().values(**row))
    return row.get("id") or uuid.uuid4()
