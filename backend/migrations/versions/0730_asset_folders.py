"""Create the folder tree, placements and per-person library state."""

from pathlib import Path

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0730"
down_revision = "0720"
branch_labels = None
depends_on = None

_TABLES = (
    "asset_folders",
    "asset_folder_placements",
    "asset_folder_content_tuples",
    "asset_shortcuts",
    "library_stars",
    "library_recents",
)


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0730_asset_folders.sql"
    op.execute(source.read_text())
    for table in tenant_tables(op.get_bind()):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS lodge_authorize_library_call(text, text)")
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE {table} CASCADE")
    op.execute("DROP TABLE asset_folder_content_dirty")
    for signature in (
        "lodge_private.folder_tuple(uuid, uuid)",
        "lodge_private.folder_effective(uuid)",
        "lodge_private.project_root_folder(uuid)",
        "lodge_private.library_actor()",
        "lodge_private.assert_library_caller(uuid, text, jsonb)",
        "lodge_private.library_system_session()",
        "lodge_private.folder_integrity()",
        "public.lodge_library_placed_kind(text)",
        "lodge_private.library_asset_table(text)",
    ):
        op.execute(f"DROP FUNCTION {signature}")
