"""Recover missing Library placement attribution from persisted asset creators.

Migration 0731 placed existing assets without recording placed_by. My files
uses that attribution to prevent people from hiding a teammate's assets.
Only recover known creators; never infer ownership from project membership.
"""

from alembic import op

revision = "0752"
down_revision = "0751"
branch_labels = None
depends_on = None

# Frozen inventory of Library assets with persisted human creator evidence.
_CREATORS = (
    ("app_workspace", "app_workspaces", "created_by"),
    ("document_workspace", "document_workspaces", "created_by"),
    ("file", "files", "created_by"),
    ("model", "model_assets", "created_by"),
    ("ontology_workspace", "ontology_workspaces", "created_by"),
    ("published_dataset", "published_datasets", "published_by"),
    ("transform", "transforms", "created_by"),
    ("video", "videos", "created_by"),
    ("video_workspace", "video_workspaces", "created_by"),
    ("workflow_automation", "managed_pipeline_definitions", "created_by"),
)


def upgrade() -> None:
    for kind, table, creator in _CREATORS:
        op.execute(
            f"UPDATE public.asset_folder_placements p SET placed_by = a.{creator} "
            f"FROM public.{table} a "
            f"WHERE p.asset_kind = '{kind}' AND p.logical_asset_id = a.id "
            f"AND p.project_id = a.project_id "
            f"AND p.tenant_id IS NOT DISTINCT FROM a.tenant_id "
            f"AND p.placed_by IS NULL AND a.{creator} IS NOT NULL"
        )


def downgrade() -> None:
    """Retain recovered creator evidence; no schema change needs reversal."""
