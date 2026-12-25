"""Move connection pipelines out of their creator's My files into the project.

A connection's base pipeline (the one holding its sync step) was created
wherever its creator's requests landed, which for a person is their My files.
Other members could see and use the connection but not its pipeline, so they
could not run its sync. Anyone who can use a connection can now use its
pipeline: each one in someone's My files moves to the project root.
Connections are not kept in Library folders, so the root is where they live.
Moving the placement as the table owner fires the existing My files triggers,
which withdraw the owner-only sharing exactly as a move out of My files does.
"""

from alembic import op

revision = "0767"
down_revision = "0766"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE public.asset_folder_placements p
        SET folder_id = lodge_private.project_root_folder(p.project_id)
        FROM public.asset_folders f
        WHERE f.id = p.folder_id
          AND f.owner_user_id IS NOT NULL
          AND p.asset_kind = 'workflow_automation'
          AND p.purged_at IS NULL
          AND p.trashed_at IS NULL
          AND EXISTS (
              SELECT 1
              FROM public.managed_pipeline_definitions d
              JOIN public.managed_pipeline_nodes n ON n.definition_id = d.id
              WHERE d.id = p.logical_asset_id
                AND d.project_id = p.project_id
                AND d.archived_at IS NULL
                AND n.node_type = 'connector_sync'
          )
        """
    )


def downgrade() -> None:
    # Returning pipelines to a person's My files would hide them from members who
    # use their connections again; the previous private placement is not restored.
    pass
