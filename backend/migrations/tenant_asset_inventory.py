"""The asset inventory a tenant administrator reports on, rendered as frozen SQL.

``/admin/asset-health`` counts and lists every project asset of the caller's
tenant, whether or not the caller reads the project. The database function
``lodge_private.tenant_asset_inventory`` returns that inventory (id, name, size
and kind of each live asset, never content), and applies the record policies
by hand: access tuple, hold and (until 0888 removed it from the live function)
pending refresh. The per-kind selects are the
application's own (``workspace_query._kind_arm_select``) compiled once, so the
function and the route cannot disagree about what a live asset is. A contract
test compares ``inventory_selects`` with the frozen file; a new asset kind
fails it until the file is regenerated with ``render``. ``_VISIBLE`` keeps the
pending-refresh clause because 0846 applied it and 0888 removes it; a migration
that applies a regenerated file drops that clause from ``_VISIBLE`` first.
"""

from __future__ import annotations

import json
import re

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from backend.modules.assets.registry import gallery_visible_kinds
from backend.modules.assets.workspace_query import _asset_table, _kind_arm_select

_VISIBLE = (
    '("{table}".access_tuple_id IS NULL OR "{table}".access_tuple_id = ANY (p_tuples)) '
    "AND \"{table}\".id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('{kind}'))) "
    'AND "{table}".project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects()))'
)


def inventory_selects() -> list[str]:
    """One select per project-scoped gallery kind, in registry order."""
    selects: list[str] = []
    for info in gallery_visible_kinds():
        if not info.is_project_scoped:
            continue
        table = _asset_table(info)
        statement = _kind_arm_select(info, None).where(
            sa.text(_VISIBLE.format(table=table.name, kind=info.kind.value)),
            sa.literal_column(f'"{table.name}".project_id').is_not(None),
        )
        selects.append(_literal_sql(statement))
    return selects


def _literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        return "'" + json.dumps(value).replace("'", "''") + "'::jsonb"
    return "'" + str(value).replace("'", "''") + "'"


def _literal_sql(statement: sa.Select) -> str:
    """The statement with its bound values written in, as one plain SQL text."""
    compiled = statement.compile(dialect=postgresql.dialect())
    sql = str(compiled)

    def literal(match: re.Match[str]) -> str:
        name = match.group(1)
        value = _literal(compiled.params[name])
        # SQLAlchemy versions differ on whether they render string bind casts.
        # Keep the reviewed frozen inventory stable in either environment.
        if isinstance(compiled.binds[name].type, sa.String) and not sql[match.end() :].startswith(
            "::"
        ):
            value += "::VARCHAR"
        return value

    return re.sub(
        r"%\((\w+)\)s",
        literal,
        sql,
    )


def render() -> str:
    """The frozen body of ``lodge_private.tenant_asset_inventory``'s query."""
    wrapped = [
        "SELECT q.project_id, q.kind, q.id, q.name, q.size_metric, q.tenant_id, q.updated_at, "
        "(q.archived_at IS NOT NULL) AS archived "
        f"FROM ({select}) q"
        for select in inventory_selects()
    ]
    return "\nUNION ALL\n".join(wrapped) + "\n"


TEMPLATE = "0846_tenant_admin_aggregates.template.sql"
FROZEN = "0846_tenant_admin_aggregates.sql"


def frozen_sql(template: str) -> str:
    """The migration's SQL: the template with the rendered inventory written in."""
    indented = "\n".join("        " + line.rstrip() for line in render().rstrip("\n").splitlines())
    return template.replace("__INVENTORY__", indented)


if __name__ == "__main__":
    from pathlib import Path

    sql = Path(__file__).parent / "sql"
    (sql / FROZEN).write_text(frozen_sql((sql / TEMPLATE).read_text()))
