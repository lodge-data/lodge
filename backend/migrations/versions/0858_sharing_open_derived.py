"""Opening an item gives its viewing key to its new audience, so its outputs open with it."""

from pathlib import Path

from alembic import op

revision = "0858_sharing_open_derived"
down_revision = "0857_identity_guard_population"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Sent as written: no bind parameters, so literals such as ':project' and
    # LIKE patterns reach PostgreSQL unchanged. ``execution_options`` changes
    # the shared migration connection in place, so the previous mode is
    # restored: a later migration in the same run must still bind parameters.
    connection = op.get_bind()
    previous = connection.get_execution_options().get("no_parameters", False)
    connection.execution_options(no_parameters=True)
    try:
        root = Path(__file__).parents[1] / "sql"
        for name in ("0858_sharing_open_derived.sql", "0858_sharing_open_backfill.sql"):
            connection.exec_driver_sql((root / name).read_text())
    finally:
        connection.execution_options(no_parameters=previous)


def downgrade() -> None:
    raise RuntimeError("Opened items' audiences and their sharing decisions must be retained")
