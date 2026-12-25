"""Immutable access requirements and transactionally maintained principal visibility."""

from pathlib import Path

from alembic import op

revision = "0679a"
down_revision = "0680"
branch_labels = None
depends_on = None


def upgrade() -> None:
    source = Path(__file__).parents[1] / "sql" / "0679a_data_access_tuples.sql"
    op.execute(source.read_text())


def downgrade() -> None:
    for name in (
        "principal_visible_tuples",
        "access_principal_grants",
        "access_tuples",
        "access_keys",
        "access_dimensions",
    ):
        op.execute(f"DROP TABLE {name} CASCADE")
    for signature in (
        "lodge_access_validate()",
        "lodge_refresh_access_visibility(uuid, text, text)",
        "lodge_access_changed()",
        "lodge_access_grants_changed()",
        "lodge_intern_access_tuple(uuid, jsonb, uuid[])",
        "lodge_private.tuple_allows(uuid, jsonb, uuid[], text, text)",
        "lodge_has_access_principal()",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {signature} CASCADE")
    op.execute("DROP SCHEMA lodge_private")
