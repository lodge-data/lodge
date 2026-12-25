"""Preserve legacy marking decisions as source-owned canonical requirements."""

from alembic import op

from backend.migrations.marking_install import install_marking_revision

revision = "0704"
down_revision = "0703"
branch_labels = None
depends_on = None


def upgrade() -> None:
    install_marking_revision(
        op,
        revision,
        (
            "0704_marking_source_schema.sql",
            "0704_marking_sources.sql",
            "0704_marking_controls.sql",
            "0704_marking_effective_operations.sql",
            "0704_marking_column_sources.sql",
            "0704_marking_lineage_authority.sql",
            "0704_marking_withdrawal_authority.sql",
            "0704_source_generation_schema.sql",
            "0704_source_generations.sql",
            "0704_marking_generation_schema.sql",
            "0704_marking_generation_walk.sql",
            "0704_marking_propagation.sql",
            "0704_marking_generation_queue.sql",
            "0704_marking_generation_jobs.sql",
            "0704_marking_transfers.sql",
            "0704_marking_aliases.sql",
            "0704_marking_metadata.sql",
        ),
        final_files=("0704_marking_conversion.sql", "0704_marking_generation_backfill.sql"),
        trigger_count=11,
    )


def downgrade() -> None:
    raise RuntimeError("Original marking decisions, sources and removal approvals must be retained")
