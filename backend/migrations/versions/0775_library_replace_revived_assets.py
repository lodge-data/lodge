"""Place an asset deleted forever again when a sync or re-ingest brings it back.

See ``sql/0775_library_replace_revived_assets.sql``. The upgrade also repairs
connector output that was already brought back while its placement stayed
purged. The downgrade restores the 0749 placement and owner trigger functions,
derived from their 0749 text so the two cannot drift.
"""

from pathlib import Path

from alembic import op

revision = "0775"
down_revision = "0774"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_RESTORED = (
    ("0749_library_my_files.sql", "CREATE FUNCTION lodge_private.placement_owner_move()"),
    (
        "0749_library_my_files_sharing.sql",
        "CREATE OR REPLACE FUNCTION lodge_private.place_new_asset()",
    ),
)


def _function_0749(file_name: str, header: str) -> str:
    source = (_SQL / file_name).read_text()
    start = source.index(header)
    end = source.index("$fn$;", start) + len("$fn$;")
    return source[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    op.execute((_SQL / "0775_library_replace_revived_assets.sql").read_text())


def downgrade() -> None:
    # The revive triggers depend on their function and go with it.
    op.execute("DROP FUNCTION lodge_private.place_revived_asset() CASCADE")
    for file_name, header in _RESTORED:
        op.execute(_function_0749(file_name, header))
    for signature in (
        "lodge_private.replace_revived_asset(uuid, text, uuid)",
        "lodge_private.placement_retired(uuid, text, uuid)",
        "lodge_private.new_asset_destination(uuid, uuid, uuid)",
        "lodge_private.requested_destination()",
    ):
        op.execute(f"DROP FUNCTION {signature}")
