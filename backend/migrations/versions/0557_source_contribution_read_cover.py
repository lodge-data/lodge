"""Cover exact source-contribution checks without fetching provenance payloads.

Revision ID: 0557
Revises: 0556
"""

from alembic import op

from backend.migrations.concurrent_indexes import replace_index_concurrently

revision = "0557"
down_revision = "0556"
branch_labels = None
depends_on = None


def _replace(include: list[str], suffix: str) -> None:
    replace_index_concurrently(
        op,
        index_name="ix_entity_tabular_contrib_row",
        replacement_name=f"ix_entity_tabular_contrib_row_{suffix}_build",
        table_name="entity_tabular_contributions",
        columns=["tenant_id", "mapping_id", "row_key", "id"],
        expected_fragments=(
            "(tenant_id, mapping_id, row_key, id)",
            "include (" + ", ".join(include) + ")",
        ),
        include=include,
    )


def upgrade() -> None:
    _replace(["project_id", "project_branch_id", "entity_id", "relationship_id"], "proof")


def downgrade() -> None:
    _replace(["project_id", "project_branch_id"], "scope")
