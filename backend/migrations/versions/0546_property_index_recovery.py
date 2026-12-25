"""Retain exact property-index work and immutable replacement executions.

Revision ID: 0546
Revises: 0545
"""

import sqlalchemy as sa
from alembic import op

revision = "0546"
down_revision = "0545"
branch_labels = None
depends_on = None


def _queue_protocol(version: int) -> None:
    table = "tabular_ontology_property_index_runs"
    queued = "'queued', 'queued_v2'" if version == 2 else "'queued'"
    running = (
        "'running', 'running_v2', 'stalled', 'stalled_v2'"
        if version == 2
        else "'running', 'stalled'"
    )
    op.drop_constraint("ck_tabular_property_index_status", table, type_="check")
    op.create_check_constraint(
        "ck_tabular_property_index_status",
        table,
        f"status IN ({queued}, {running}, 'completed', 'failed', 'cancelled')",
    )
    for suffix, column, statuses in (
        ("lease", "lease_expires_at", f"{queued}, {running}"),
        ("dispatch", "dispatch_expires_at", queued),
    ):
        name = f"ix_{table}_run_{suffix}_active"
        op.drop_index(name, table_name=table)
        op.create_index(name, table, [column], postgresql_where=sa.text(f"status IN ({statuses})"))


def upgrade() -> None:
    _queue_protocol(2)
    op.add_column(
        "tabular_ontology_property_index_runs",
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "tabular_ontology_property_index_runs",
        sa.Column(
            "replaces_run_id", sa.Uuid(), sa.ForeignKey("tabular_ontology_property_index_runs.id")
        ),
    )
    op.drop_constraint(
        "uq_tabular_property_index_materialization",
        "tabular_ontology_property_index_runs",
        type_="unique",
    )
    op.create_index(
        "uq_tabular_property_index_materialization",
        "tabular_ontology_property_index_runs",
        ["materialization_run_id", "project_branch_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "tabular_property_index_work_entities",
        sa.Column(
            "materialization_run_id",
            sa.Uuid(),
            sa.ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("generation", sa.Uuid(), primary_key=True),
        sa.Column("entity_id", sa.Uuid(), primary_key=True),
    )


def downgrade() -> None:
    # Histories and unfinished selections cannot be discarded on rollback.
    connection = op.get_bind()
    if connection.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM tabular_property_index_work_entities)")
    ).scalar():
        raise RuntimeError("Retained property index work prevents lossless downgrade")
    if connection.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM tabular_ontology_property_index_runs "
            "WHERE NOT is_current)"
        )
    ).scalar():
        raise RuntimeError("Property index replacement history prevents lossless downgrade")
    if connection.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM tabular_ontology_property_index_runs "
            "WHERE status IN ('queued_v2', 'running_v2', 'stalled_v2'))"
        )
    ).scalar():
        raise RuntimeError("Pending protocol-v2 work prevents downgrade")
    _queue_protocol(1)
    op.drop_table("tabular_property_index_work_entities")
    op.drop_index(
        "uq_tabular_property_index_materialization",
        table_name="tabular_ontology_property_index_runs",
    )
    op.create_unique_constraint(
        "uq_tabular_property_index_materialization",
        "tabular_ontology_property_index_runs",
        ["materialization_run_id", "project_branch_id"],
        postgresql_nulls_not_distinct=True,
    )
    op.drop_column("tabular_ontology_property_index_runs", "replaces_run_id")
    op.drop_column("tabular_ontology_property_index_runs", "is_current")
