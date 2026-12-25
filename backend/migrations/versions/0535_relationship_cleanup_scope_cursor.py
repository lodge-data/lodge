"""Serve relationship cleanup cursor pages within the projector scope.

Revision ID: 0535
Revises: 0534
"""

from alembic import op

from backend.migrations.concurrent_indexes import replace_index_concurrently

revision = "0535"
down_revision = "0534"
branch_labels = None
depends_on = None

_INDEX = "ix_ontology_relationship_contrib_scope"
_TABLE = "ontology_relationship_contributions"
_SCOPE = ["tenant_id", "projector_id", "write_scope"]


def upgrade() -> None:
    replace_index_concurrently(
        op,
        index_name=_INDEX,
        replacement_name="ix_rel_contrib_scope_cursor_build",
        table_name=_TABLE,
        columns=[*_SCOPE, "id"],
        expected_fragments=("(tenant_id, projector_id, write_scope, id)",),
    )


def downgrade() -> None:
    replace_index_concurrently(
        op,
        index_name=_INDEX,
        replacement_name="ix_rel_contrib_scope_restore_build",
        table_name=_TABLE,
        columns=_SCOPE,
        expected_fragments=("(tenant_id, projector_id, write_scope)",),
    )
