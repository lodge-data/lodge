"""Add the library operations: create, move, trash, restore and folder access."""

from pathlib import Path

from alembic import op

revision = "0732"
down_revision = "0731"
branch_labels = None
depends_on = None

_FUNCTIONS = (
    "public.lodge_library_purge_expired(timestamptz, integer)",
    "public.lodge_library_unchangeable(uuid, uuid[], uuid[])",
    "lodge_private.assert_library_batch_changeable(uuid, uuid)",
    "lodge_private.library_contents_changeable(uuid, uuid, uuid)",
    "public.lodge_library_delete_forever(uuid, uuid[])",
    "public.lodge_library_restore(uuid, uuid[])",
    "public.lodge_library_trash(uuid, jsonb, boolean)",
    "public.lodge_library_access_names(uuid, uuid[])",
    "public.lodge_library_access_vocabulary(uuid)",
    "public.lodge_library_item_access(uuid, text, uuid, text, text)",
    "public.lodge_library_set_folder_access(uuid, uuid, jsonb, uuid[], boolean)",
    "public.lodge_library_move(uuid, jsonb, uuid, boolean)",
    "public.lodge_library_ensure_paths(uuid, uuid, text[])",
    "public.lodge_library_create_shortcut(uuid, uuid, text, uuid, text)",
    "public.lodge_library_rename_shortcut(uuid, uuid, text)",
    "public.lodge_library_rename_folder(uuid, uuid, text)",
    "public.lodge_library_create_folder(uuid, uuid, text)",
    "public.lodge_library_root(uuid)",
    "lodge_private.purge_batches(uuid, uuid[])",
    "lodge_private.set_assets_archived(uuid, jsonb, boolean)",
    "lodge_private.batch_refs(uuid, uuid[])",
    "lodge_private.new_folder(uuid, uuid, text)",
    "lodge_private.folder_item_counts(uuid[])",
    "lodge_private.transition_summary(jsonb)",
    "lodge_private.recompute_subtree(uuid, uuid)",
    "lodge_private.sync_folder_placements(uuid, uuid)",
    "lodge_private.folder_subtree(uuid)",
    "lodge_private.lock_folders(uuid[])",
)


def upgrade() -> None:
    folder = Path(__file__).parents[1] / "sql"
    for name in ("operations", "access", "trash"):
        op.execute((folder / f"0732_library_{name}.sql").read_text())


def downgrade() -> None:
    for signature in _FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
