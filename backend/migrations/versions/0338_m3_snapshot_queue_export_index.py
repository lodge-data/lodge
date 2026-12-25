"""Index snapshot-backed M3 queue exports.

Re-parented from the duplicate revision 0331 -- it collided with
0331_operational_ontology_graph (both revision "0331", both down_revision "0330"),
splitting the migration graph into two heads and breaking ``alembic upgrade head`` for
every deploy. Moved to the end of the chain (after 0337). Idempotent CREATE so it is
safe on any DB regardless of whether the collided revision was partially applied.

Revision ID: 0338
Revises: 0337
"""

from __future__ import annotations

from alembic import op

revision = "0338"
down_revision = "0337"
branch_labels = None
depends_on = None

_INDEX_NAME = "ix_resolution_decisions_m3_block_export"


def upgrade() -> None:
    # Idempotent so re-parenting is safe whether or not the index already exists (the
    # original collided 0331 may have been partially applied on some databases).
    op.execute(
        f"""
        CREATE INDEX IF NOT EXISTS {_INDEX_NAME}
        ON entity_resolution_decisions
            (project_id, tenant_id, status, source_kind, entity_type_name, evidence_value, id)
        WHERE source_kind = 'm3_v117_block' AND status = 'proposed'
        """
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {_INDEX_NAME}")
