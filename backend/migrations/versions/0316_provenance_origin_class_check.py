"""Fail-closed origin-class/emitter-kind pairs on provenance operations.

The %AI reliability metric is a count over ``origin_class``; until now
that column was a free-form claim. This CHECK pins each emitter kind to
the origin classes it may assert, so the AI boundary (``agent`` <=>
``ai_created``) holds even for raw SQL writes. Mirrors
``ALLOWED_ORIGIN_CLASSES_BY_EMITTER_KIND`` in the mutation gateway; the
origin-class sacred contract test keeps the two in sync.

``NOT VALID``: legacy rows predate canonical emitter kinds (some carry
``user``); the operations log is append-only, so enforcing on new rows
only is sufficient and avoids a backfill.

Revision ID: 0316
Revises: 0315
"""

from alembic import op

revision = "0316"
down_revision = "0315"
branch_labels = None
depends_on = None

CONSTRAINT_NAME = "ck_provenance_origin_class_emitter_pairs"

PAIRS_SQL = """(
    (emitter_kind = 'agent' AND origin_class = 'ai_created')
    OR (
        emitter_kind = 'user_direct'
        AND origin_class IN ('human_authored', 'legacy_unattributed')
    )
    OR (
        emitter_kind = 'system'
        AND origin_class IN (
            'human_authored',
            'deterministic_system',
            'connector_imported',
            'legacy_unattributed'
        )
    )
)"""


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE asset_provenance_operations "
        f"ADD CONSTRAINT {CONSTRAINT_NAME} CHECK {PAIRS_SQL} NOT VALID"
    )


def downgrade() -> None:
    op.execute(
        f"ALTER TABLE asset_provenance_operations DROP CONSTRAINT IF EXISTS {CONSTRAINT_NAME}"
    )
