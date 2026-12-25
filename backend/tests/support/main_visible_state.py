"""Main-visible state of a project, in a form two merge implementations can compare.

``main_visible_state`` reads every layered and relabel-at-merge table
(``backend.core.project_branches.merge_classes``) through the one Main visibility
rule, ``branch_visibility.main_owned_sql``, and returns each table as a sorted
list of canonical rows. Two merges of the same fixture are equivalent when their
states are equal.

What is left out, and why:

- ``project_branch_id`` and the derived namespace ``branch_scope_id``: a merge
  may make a row Main by relabelling it or by membership, and the label is not
  content.
- ``created_at`` and ``updated_at``: bookkeeping stamped by whoever writes.
- Row identity that a merge creates rather than carries. Every UUID (as a
  value, or inside a string or JSON document) is replaced by the fixture's name
  for it; a UUID the fixture did not create (merge provenance records, a
  resource re-inserted by merge, a copy-on-write working copy) becomes
  ``<generated>``. Rows remain distinguishable by their content columns.
- Timestamps, including ISO timestamps inside JSON documents, become
  ``<time>`` unless ``labels`` names them: run clocks differ.
"""

from __future__ import annotations

import datetime as dt
import decimal
import enum
import json
import re
import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select, text
from sqlmodel import Session, SQLModel

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.project_branches.merge_classes import LAYERED_TABLES, RELABEL_AT_MERGE_TABLES
from backend.models.registry import register_models

EXCLUDED_COLUMNS = frozenset({"project_branch_id", "branch_scope_id", "created_at", "updated_at"})
GENERATED = "<generated>"
TIME = "<time>"
_UUID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_TIME_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$")

# Tables without a project column, scoped through the row they belong to.
_PROJECT_SCOPE_JOINS = {
    "tabular_relationship_assertions": (
        "EXISTS (SELECT 1 FROM entity_relationships scope_row "
        "WHERE scope_row.id = tabular_relationship_assertions.relationship_id "
        "AND scope_row.project_id = :project_id)"
    ),
}

MainVisibleState = dict[str, list[dict[str, Any]]]


def compared_tables() -> list[str]:
    # Queued background work depends on what else this process loaded, not on the merge.
    return sorted((set(LAYERED_TABLES) | set(RELABEL_AT_MERGE_TABLES)) - {"asset_graph_executions"})


def main_visible_state(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    labels: Mapping[Any, str],
) -> MainVisibleState:
    """Every compared table's Main rows for one project, canonicalized by ``labels``."""

    return _visible_state(
        session, project_id=project_id, tenant_id=tenant_id, labels=labels, branch_id=None
    )


def branch_visible_state(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    labels: Mapping[Any, str],
    branch_id: uuid.UUID,
) -> MainVisibleState:
    """Main's rows plus ``branch_id``'s own rows: what the branch reads on top of Main."""

    return _visible_state(
        session, project_id=project_id, tenant_id=tenant_id, labels=labels, branch_id=branch_id
    )


def _visible_state(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    labels: Mapping[Any, str],
    branch_id: uuid.UUID | None,
) -> MainVisibleState:
    register_models()
    session.flush()
    state: MainVisibleState = {}
    for name in compared_tables():
        table = SQLModel.metadata.tables[name]
        columns = [column for column in table.c if column.name not in EXCLUDED_COLUMNS]
        scope = _scope_sql(name, table.c.keys())
        owned = main_owned_sql(name, table=name)
        if branch_id is not None:
            owned = f"({owned} OR {name}.project_branch_id = :branch_id)"
        statement = select(*columns).where(text(f"{owned} AND {scope}"))
        rows = [
            {column.name: _canonical(value, labels) for column, value in zip(columns, row)}
            for row in session.execute(
                statement,
                {"project_id": project_id, "tenant_id": tenant_id, "branch_id": branch_id},
            )
        ]
        if rows:
            state[name] = sorted(rows, key=lambda row: json.dumps(row, sort_keys=True))
    return state


def _scope_sql(name: str, columns: list[str]) -> str:
    if "project_id" in columns:
        return f"{name}.project_id = :project_id"
    if name in _PROJECT_SCOPE_JOINS:
        return _PROJECT_SCOPE_JOINS[name]
    # Tenant-scoped children; the fixture's tenant holds only its own project.
    return f"{name}.tenant_id = :tenant_id"


def _canonical(value: Any, labels: Mapping[Any, str]) -> Any:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, uuid.UUID):
        return labels.get(value, GENERATED)
    if isinstance(value, str):
        if _TIME_TEXT.match(value):
            return TIME
        return _UUID_TEXT.sub(lambda match: _label_text(match.group(0), labels), value)
    if isinstance(value, float | decimal.Decimal):
        return round(float(value), 9)
    if isinstance(value, dt.datetime | dt.date):
        return labels.get(value, TIME)
    if isinstance(value, enum.Enum):
        return _canonical(value.value, labels)
    if isinstance(value, Mapping):
        return {str(key): _canonical(item, labels) for key, item in sorted(value.items())}
    if isinstance(value, list | tuple):
        return [_canonical(item, labels) for item in value]
    if hasattr(value, "tolist"):
        return _canonical(value.tolist(), labels)
    return str(value)


def _label_text(raw: str, labels: Mapping[Any, str]) -> str:
    return labels.get(uuid.UUID(raw), GENERATED)


__all__ = [
    "EXCLUDED_COLUMNS",
    "GENERATED",
    "MainVisibleState",
    "TIME",
    "branch_visible_state",
    "compared_tables",
    "main_visible_state",
]
