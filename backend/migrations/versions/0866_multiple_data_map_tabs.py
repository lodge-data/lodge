"""Allow independent tabs for a project's Data Map."""

from alembic import op

revision = "0866_multiple_data_map_tabs"
down_revision = "0865_mapping_refresh_pause"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX uq_conversation_workspace_tabs_workspace")
    op.execute("""
        CREATE UNIQUE INDEX uq_conversation_workspace_tabs_workspace
        ON conversation_workspace_tabs
            (conversation_id, workspace_kind, workspace_id, project_branch_id)
        NULLS NOT DISTINCT
        WHERE closed_at IS NULL AND workspace_kind <> 'ontology'
    """)


def downgrade() -> None:
    # The old index refuses a downgrade while duplicate open tabs exist.
    op.execute("DROP INDEX uq_conversation_workspace_tabs_workspace")
    op.execute("""
        CREATE UNIQUE INDEX uq_conversation_workspace_tabs_workspace
        ON conversation_workspace_tabs
            (conversation_id, workspace_kind, workspace_id, project_branch_id)
        NULLS NOT DISTINCT WHERE closed_at IS NULL
    """)
