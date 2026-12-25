"""Protect lineage endpoints and shared summaries of governed projects."""

from pathlib import Path

from alembic import op

revision = "0682"
down_revision = "0681"
branch_labels = None
depends_on = None

_SHARED = (
    "ontology_property_facet_summary",
    "summary_projection_snapshots",
    "summary_projection_partitions",
)


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0682_lineage_and_summary_access.sql"
    op.execute(source.read_text())


def install_policies(operations) -> None:
    operations.execute(
        "CREATE POLICY lodge_endpoint_access ON asset_edges AS RESTRICTIVE FOR ALL "
        "USING ((SELECT lodge_has_access_principal()) "
        "AND lodge_asset_endpoint_visible(upstream_kind, upstream_id) "
        "AND lodge_asset_endpoint_visible(downstream_kind, downstream_id)) "
        "WITH CHECK ((SELECT lodge_has_access_principal()) "
        "AND lodge_asset_endpoint_visible(upstream_kind, upstream_id) "
        "AND lodge_asset_endpoint_visible(downstream_kind, downstream_id))"
    )
    for table in _SHARED:
        operations.execute(
            f"CREATE POLICY lodge_shared_summary_access ON {table} AS RESTRICTIVE FOR SELECT "
            "USING (lodge_project_unrestricted_access(project_id))"
        )


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_asset_endpoint_visible(text, uuid)")
    op.execute("DROP FUNCTION lodge_project_unrestricted_access(uuid)")
