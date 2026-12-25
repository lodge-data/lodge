"""An operation check skips the hold its own transaction placed.

Changing a classification rule's input holds the record until the access
worker reclassifies it. Reads have skipped a hold placed by the reader's own
transaction since 0790 (``lodge_access_held_targets``), but operation checks
(``lodge_denied_access_operations``) never did. A person's merge rewrites the
survivor, which holds it, then admits a write to the same survivor to fold the
retired records' edits, and refused itself: every reviewed merge of a
record such a rule reads failed. Every other transaction still sees the hold
until the record is reclassified.

Revision ID: 0884_writer_skips_own_hold
Revises: 0883_keep_prior_visibility
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0884_writer_skips_own_hold"
down_revision = "0883_keep_prior_visibility"
branch_labels = None
depends_on = None

_SIGNATURE = "public.lodge_denied_access_operations(uuid,text,uuid[],text)"
_HOLD = "AND h.target_kind=p_kind AND h.target_id=t.logical_id AND p_operation=ANY(h.operations)"
_HOLD_OF_ANOTHER_WRITER = (
    _HOLD + "\n          AND NOT coalesce(h.writer_xact = pg_current_xact_id_if_assigned(), false)"
)


def _replace(old: str, new: str) -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    op.execute(apply(_SIGNATURE, definition, (Edit(old, new),)))


def upgrade() -> None:
    _replace(_HOLD, _HOLD_OF_ANOTHER_WRITER)


def downgrade() -> None:
    _replace(_HOLD_OF_ANOTHER_WRITER, _HOLD)
