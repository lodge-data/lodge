"""Cover scoped branch identity lookups without loading change payloads.

Revision ID: 0558
Revises: 0557
"""

from alembic import op

from backend.migrations.concurrent_indexes import replace_index_concurrently

revision = "0558"
down_revision = "0557"
branch_labels = None
depends_on = None


def _replace(covered: bool) -> None:
    for key, columns, include in (
        (
            "resource_id",
            ["resource_id"],
            ["branch_id", "project_id", "tenant_id", "resource_kind", "logical_resource_id"],
        ),
        (
            "overlay_lookup",
            ["branch_id", "resource_kind", "logical_resource_id"],
            ["project_id", "tenant_id", "resource_id"],
        ),
    ):
        key_definition = "(" + ", ".join(columns) + ")"
        replace_index_concurrently(
            op,
            index_name=f"ix_project_branch_changes_{key}",
            replacement_name=f"ix_branch_{key}_{'cover' if covered else 'plain'}_build",
            table_name="project_branch_changes",
            columns=columns,
            expected_fragments=(key_definition, "include (" + ", ".join(include) + ")")
            if covered
            else (key_definition,),
            unexpected_fragments=() if covered else ("include",),
            include=include if covered else None,
        )


def upgrade() -> None:
    _replace(True)


def downgrade() -> None:
    _replace(False)
