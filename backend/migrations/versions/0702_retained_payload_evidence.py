"""Retain complete source admission for cached payloads and independent copies."""

from pathlib import Path

from alembic import op

revision = "0702"
down_revision = "0701"
branch_labels = None
depends_on = None


def upgrade() -> None:
    directory = Path(__file__).parents[1] / "sql"
    op.execute((directory / "0702_access_operation_completeness.sql").read_text())
    op.execute((directory / "0702_sealed_video_sources.sql").read_text())


def downgrade() -> None:
    op.execute("DROP TRIGGER lodge_sealed_video_file_changed ON files")
    op.execute("DROP TRIGGER lodge_sealed_video_parent_changed ON videos")
    op.execute("DROP FUNCTION lodge_private.clock_sealed_video_source()")
    directory = Path(__file__).parents[1] / "sql"
    source = (directory / "0699_access_operations.sql").read_text()
    begin = source.index("CREATE FUNCTION lodge_private.copy_access_operations(")
    end = source.index("$fn$;", begin) + len("$fn$;")
    op.execute(source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    op.execute("DROP FUNCTION lodge_assert_complete_access_operations(uuid,text,uuid,text[])")
    op.execute(
        "DROP FUNCTION lodge_private.assert_complete_access_operations(uuid,text,uuid,text[])"
    )
