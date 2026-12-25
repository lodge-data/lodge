"""Certified native-file identity positions.

Revision ID: 0542
Revises: 0541
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0542"
down_revision = "0541"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_table_identity_file_indexes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_branch_id", sa.Uuid(), sa.ForeignKey("project_branches.id", ondelete="CASCADE")
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "datatable_id",
            sa.Uuid(),
            sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "file_id",
            sa.Uuid(),
            sa.ForeignKey("data_table_files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("parquet_object_key", sa.String(512), nullable=False),
        sa.Column("identity_fingerprint", sa.String(64), nullable=False),
        sa.Column("identity_configuration", postgresql.JSONB(), nullable=False),
        sa.Column(
            "builder_run_id",
            sa.Uuid(),
            sa.ForeignKey("tabular_ontology_materialization_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("physical_rows", sa.BigInteger(), nullable=False),
        sa.Column("indexed_rows", sa.BigInteger(), nullable=False),
        sa.Column("invalid_rows", sa.BigInteger(), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "physical_rows >= 0 AND indexed_rows >= 0 AND invalid_rows >= 0",
            name="ck_identity_file_counts",
        ),
        sa.CheckConstraint(
            "NOT complete OR indexed_rows + invalid_rows = physical_rows",
            name="ck_identity_file_complete",
        ),
    )
    op.create_index(
        "uq_identity_file_scope",
        "data_table_identity_file_indexes",
        ["datatable_id", "file_id", "identity_fingerprint", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_data_table_identity_file_indexes_tenant_id",
        "data_table_identity_file_indexes",
        ["tenant_id"],
    )
    op.create_index(
        "ix_data_table_identity_file_indexes_project_branch_id",
        "data_table_identity_file_indexes",
        ["project_branch_id"],
    )
    op.create_table(
        "data_table_identity_file_positions",
        sa.Column(
            "coverage_id",
            sa.Uuid(),
            sa.ForeignKey("data_table_identity_file_indexes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("position", sa.BigInteger(), primary_key=True),
        sa.Column("row_key", sa.String(64), nullable=False),
        sa.CheckConstraint("position >= 0", name="ck_identity_file_position"),
    )
    op.create_index(
        "ix_identity_file_key",
        "data_table_identity_file_positions",
        ["coverage_id", "row_key", "position"],
    )


def downgrade() -> None:
    op.drop_table("data_table_identity_file_positions")
    op.drop_table("data_table_identity_file_indexes")
