"""An operation check skips the dependent scans its own transaction opened.

A write that a related classification rule reads opens a dependent scan, and
while one is open ``lodge_denied_access_operations`` counts every record the
rule covers as pending. Reads have skipped the reader's own scans since 0878
(``lodge_pending_access_projects``), but operation checks never did. A
person's merge archives the retired records, which opens scans for rules that
follow relationships to them, then admits a write to the survivor to fold the
retired records' edits, and refused itself: such a reviewed
merge still failed after 0884. Every other transaction still waits for the
scan.

The other two checks 0823 gave the scan barrier keep it for every writer.
``assert_complete_access_operations`` stamps input requirements into derived
content and ``network_binary_pending`` gates the shared graph cache, so both
would persist a stale classification for other readers. This check only
decides what one transaction may do with the access it already had.

Revision ID: 0885_writer_skips_own_scan
Revises: 0884_writer_skips_own_hold
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0885_writer_skips_own_scan"
down_revision = "0884_writer_skips_own_hold"
branch_labels = None
depends_on = None

_SIGNATURE = "public.lodge_denied_access_operations(uuid,text,uuid[],text)"
_ANY_SCAN = (
    "EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans scan WHERE scan.rule_id=r.id)"
)
# The same probe 0878 gave the read barrier: two ranges on (rule_id,
# writer_xact), so a merge that opened many scans of its own stays cheap.
_FOREIGN_SCAN = (
    "EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans scan WHERE scan.rule_id=r.id\n"
    "                AND (pg_current_xact_id_if_assigned() IS NULL\n"
    "                  OR scan.writer_xact<pg_current_xact_id_if_assigned()\n"
    "                  OR scan.writer_xact>pg_current_xact_id_if_assigned()))"
)


def _replace(old: str, new: str) -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    op.execute(apply(_SIGNATURE, definition, (Edit(old, new),)))


def upgrade() -> None:
    _replace(_ANY_SCAN, _FOREIGN_SCAN)


def downgrade() -> None:
    _replace(_FOREIGN_SCAN, _ANY_SCAN)
