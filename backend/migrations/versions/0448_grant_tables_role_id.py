"""Grant tables reference a role row instead of storing a role string.

``project_members``, ``project_group_members``, ``asset_permissions`` and
``access_requests`` each stored a ``role`` string CHECK-constrained to
``viewer|editor|admin``. That constraint is what has made every "only built-in
roles are grantable" argument in this program true, and it is what has to go for a
tenant to define a role of its own.

Both columns are NOT kept. Two columns describing one authorization fact is two
sources of truth, and the loser is always the one a given reader happens to
consult -- the failure would be a grant that means one thing to the resolver and
another to the access report.

Ordering inside the revision is what makes it safe:

1. add ``role_id`` nullable,
2. backfill it from the string, per tenant,
3. ABORT if any row is still NULL, naming the table and the count,
4. only then make it NOT NULL and drop the string and its CHECK.

Step 3 is the whole safety argument. A silent default would either lose a grant or
widen it, and both are worse than a failed migration: an aborted upgrade leaves the
old column intact and the deployment simply does not proceed.

The backfill matches ``tenant_id IS NOT DISTINCT FROM``, not ``=``. Legacy grant
rows carry a NULL tenant, migration 0439 seeded a NULL-tenant built-in for exactly
those, and ``= NULL`` would match nothing and abort the upgrade on a database that
is perfectly consistent.

``ON DELETE RESTRICT``: deleting a role that grants are pointing at must be a
409 the operator can act on, listing what still uses it, rather than a cascade
that silently revokes people.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0448"
down_revision: Union[str, None] = "0447"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (table, role column, CHECK constraint name, FK/index base name)
_TABLES: tuple[tuple[str, str, str, str], ...] = (
    ("project_members", "role", "ck_project_member_role", "project_member"),
    (
        "project_group_members",
        "role",
        "ck_project_group_member_role",
        "project_group_member",
    ),
    ("asset_permissions", "role", "ck_asset_permission_role", "asset_permission"),
    ("access_requests", "requested_role", "ck_access_request_role", "access_request"),
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if not _has_table("role_definitions"):
        raise RuntimeError(
            "role_definitions is missing; migration 0439 must run before grants can "
            "reference a role row."
        )

    for table, role_col, check_name, base in _TABLES:
        if not _has_table(table):
            continue
        cols = _columns(table)
        if "role_id" not in cols:
            op.add_column(table, sa.Column("role_id", sa.Uuid(), nullable=True))
        if role_col not in cols:
            # Already migrated; nothing to backfill or drop.
            continue

        # Backfill from the string, per tenant. NOT DISTINCT FROM so a legacy
        # NULL-tenant grant finds the NULL-tenant builtin 0439 seeded for it.
        op.execute(
            sa.text(
                f"""
                UPDATE {table} AS g
                   SET role_id = r.id
                  FROM role_definitions AS r
                 WHERE r.builtin
                   AND r.project_id IS NULL
                   AND r.scope = 'project'
                   AND r.key = g.{role_col}
                   AND r.tenant_id IS NOT DISTINCT FROM g.tenant_id
                   AND g.role_id IS NULL
                """
            )
        )

        # Abort loudly rather than defaulting. A default would either lose the
        # grant or widen it, and the operator can fix the data and re-run.
        unmapped = (
            op.get_bind()
            .execute(sa.text(f"SELECT count(*) FROM {table} WHERE role_id IS NULL"))
            .scalar_one()
        )
        if unmapped:
            sample = (
                op.get_bind()
                .execute(
                    sa.text(
                        f"SELECT DISTINCT {role_col}, tenant_id FROM {table} "
                        "WHERE role_id IS NULL LIMIT 5"
                    )
                )
                .all()
            )
            raise RuntimeError(
                f"{table}: {unmapped} grant row(s) reference a role with no matching "
                f"role_definitions entry, so role_id cannot be backfilled. Unmatched "
                f"(role, tenant_id) samples: {sample}. Seed the missing built-in role "
                "rows for those tenants and re-run; nothing has been dropped."
            )

        op.alter_column(table, "role_id", nullable=False)
        op.create_foreign_key(
            f"fk_{base}_role_id",
            table,
            "role_definitions",
            ["role_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        op.create_index(f"ix_{base}_role_id", table, ["role_id"])
        op.drop_constraint(check_name, table, type_="check")
        op.drop_column(table, role_col)


def downgrade() -> None:
    """Restore the string column, mapping every custom role to ``viewer``.

    Narrowing on purpose. A tenant-authored role has no built-in equivalent, and
    the string column cannot hold one -- guessing ``admin`` would hand out
    authority the downgrade was never asked to grant. The count is logged so an
    operator can see how many grants were flattened.
    """
    for table, role_col, check_name, base in _TABLES:
        if not _has_table(table):
            continue
        cols = _columns(table)
        if role_col in cols:
            continue
        op.add_column(table, sa.Column(role_col, sa.String(length=16), nullable=True))
        op.execute(
            sa.text(
                f"""
                UPDATE {table} AS g
                   SET {role_col} = CASE
                       WHEN r.builtin AND r.key IN ('viewer', 'editor', 'admin')
                           THEN r.key
                       ELSE 'viewer'
                   END
                  FROM role_definitions AS r
                 WHERE r.id = g.role_id
                """
            )
        )
        flattened = (
            op.get_bind()
            .execute(
                sa.text(
                    f"SELECT count(*) FROM {table} AS g JOIN role_definitions AS r "
                    "ON r.id = g.role_id WHERE NOT r.builtin"
                )
            )
            .scalar_one()
        )
        if flattened:
            print(f"0448 downgrade: {table}: {flattened} custom-role grant(s) flattened to viewer")
        op.alter_column(table, role_col, nullable=False)
        op.create_check_constraint(
            check_name, table, f"{role_col} IN ('viewer', 'editor', 'admin')"
        )
        op.drop_index(f"ix_{base}_role_id", table_name=table)
        op.drop_constraint(f"fk_{base}_role_id", table, type_="foreignkey")
        op.drop_column(table, "role_id")
