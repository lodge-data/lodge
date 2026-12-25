"""Preserve delegated marking operations through exact canonical key commands."""

from alembic import op
from sqlalchemy import text

from backend.migrations.marking_install import install_marking_revision

revision = "0703"
down_revision = "0702"
branch_labels = None
depends_on = None

_FILES = (
    "0703_access_field_sources.sql",
    "0703_marking_operator_foundation.sql",
    "0703_marking_operator_reads.sql",
    "0703_marking_operator_assignments.sql",
    "0703_marking_operator_clearances.sql",
    "0703_marking_operator_configuration.sql",
    "0703_marking_operator_jobs.sql",
    "0703_marking_operator_receiver.sql",
)


def upgrade() -> None:
    install_marking_revision(
        op, revision, _FILES, final_files=("0703_access_field_backfill.sql",), trigger_count=4
    )


def downgrade() -> None:
    # Decisions and their accountable operators must survive a rollback.
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM lodge_private.marking_operator_audit) "
            "OR EXISTS(SELECT 1 FROM lodge_private.steward_markings)"
        )
    ):
        raise RuntimeError("Marking decisions and their audit evidence must be retained")
    raise RuntimeError("Field ownership must be preserved when rolling back marking administration")
