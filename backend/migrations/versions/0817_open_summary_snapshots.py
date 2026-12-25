"""Allow open-input summary snapshots alongside unrelated restricted content."""

from alembic import op

revision = "0817"
down_revision = "0816"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP POLICY lodge_shared_summary_access ON summary_projection_snapshots")
    op.execute("""
        CREATE POLICY lodge_shared_summary_access ON summary_projection_snapshots
        AS RESTRICTIVE FOR SELECT USING (
          lodge_project_unrestricted_access(project_id)
          OR (
            cache_prefix ~ '^ontology:timeseries-summary:v[0-9]+-open:'
            AND lodge_summary_inputs_open(project_id)
          )
        )
    """)
    op.execute("DROP POLICY lodge_shared_summary_access ON summary_projection_partitions")
    op.execute("""
        CREATE POLICY lodge_shared_summary_access ON summary_projection_partitions
        AS RESTRICTIVE FOR SELECT USING (
          lodge_project_unrestricted_access(project_id)
          OR EXISTS (
            SELECT 1 FROM summary_projection_snapshots snapshot
            WHERE snapshot.project_id = summary_projection_partitions.project_id
              AND snapshot.tenant_id IS NOT DISTINCT FROM summary_projection_partitions.tenant_id
              AND snapshot.project_branch_id
                  IS NOT DISTINCT FROM summary_projection_partitions.project_branch_id
              AND snapshot.shape_id = summary_projection_partitions.shape_id
              AND snapshot.revision = summary_projection_partitions.revision
              AND snapshot.cache_prefix ~ '^ontology:timeseries-summary:v[0-9]+-open:'
          )
        )
    """)


def downgrade() -> None:
    for table in ("summary_projection_snapshots", "summary_projection_partitions"):
        op.execute(f"DROP POLICY lodge_shared_summary_access ON {table}")
        op.execute(
            f"CREATE POLICY lodge_shared_summary_access ON {table} AS RESTRICTIVE FOR SELECT "
            "USING (lodge_project_unrestricted_access(project_id))"
        )
