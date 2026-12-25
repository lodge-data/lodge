"""Keep Lodge-managed access dimensions out of the Library restrict picker."""

from pathlib import Path

from alembic import op

revision = "0770"
down_revision = "0769"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def _original(name: str) -> str:
    source = (_SQL / "0732_library_access.sql").read_text()
    start = source.index(f"CREATE FUNCTION public.{name}(")
    end = source.index("$fn$;", start) + len("$fn$;")
    return source[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    op.execute((_SQL / "0770_library_system_dimensions.sql").read_text())


def downgrade() -> None:
    op.execute(_original("lodge_library_set_folder_access"))
    op.execute(_original("lodge_library_access_vocabulary"))
    op.execute("DROP FUNCTION lodge_private.system_folder_restrictions(uuid, jsonb, uuid[])")
    op.execute("DROP FUNCTION public.lodge_access_dimension_is_system(text)")
