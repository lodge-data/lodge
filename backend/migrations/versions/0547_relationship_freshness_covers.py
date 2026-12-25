"""Cover relationship input freshness with existing audit and branch indexes."""

from alembic import op

from backend.migrations.concurrent_indexes import replace_index_concurrently

revision = "0547"
down_revision = "0546"
branch_labels = None
depends_on = None

_INDEXES = (
    (
        "ix_entity_tabular_contrib_project_tenant_audit_cover",
        "entity_tabular_contributions",
        ["project_id", "tenant_id"],
        ["entity_id", "relationship_id", "error"],
        ["project_branch_id", "updated_at"],
    ),
    (
        "ix_project_branch_changes_project",
        "project_branch_changes",
        ["tenant_id", "project_id", "updated_at"],
        [],
        ["branch_id", "resource_kind"],
    ),
)


def _replace(*, expanded: bool) -> None:
    for name, table, columns, previous, added in _INDEXES:
        include = previous + added if expanded else previous
        fragments = [f".{table} using btree ({', '.join(columns)})"]
        excluded = ["unique index", " where "]
        if include:
            fragments.append(f"include ({', '.join(include)})")
        else:
            excluded.append(" include ")
        replace_index_concurrently(
            op,
            index_name=name,
            replacement_name=name + "_v0547",
            table_name=table,
            columns=columns,
            include=include or None,
            expected_fragments=tuple(fragments),
            unexpected_fragments=tuple(excluded),
        )


def upgrade() -> None:
    _replace(expanded=True)


def downgrade() -> None:
    _replace(expanded=False)
