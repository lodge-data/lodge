"""Short-circuit grant-input guard when no rule watches the touched project or fields.

``lodge_private.guard_grant_input_statement`` ran semantic projection, family
expansion, and two dynamic ``EXECUTE`` queries per enabled rule on every
``UPDATE`` of ``entities`` / ``entity_relationships`` — even when the project
had no enabled rules watching that input kind, when only ``updated_at`` /
access tuple columns changed, or when none of the rule's watched paths
intersected the modified fields.

This migration adds:
1. An immediate exit right after resolving ``projects`` when no enabled
   ``grant`` / ``classification`` rule in those projects watches the input kind.
2. A single-pass diff of changed top-level keys (excluding ``updated_at``,
   ``own_access_tuple_id``, ``access_tuple_id``) and changed ``properties`` keys
   on ``UPDATE``, exiting early when empty and skipping per-rule dynamic
   ``EXECUTE`` queries when none of the rule's watched paths changed.

Revision ID: 0967_fast_grant_input_guard
Revises: 0966_login_provider_identity
"""

from pathlib import Path

from alembic import op

revision = "0967_fast_grant_input_guard"
down_revision = "0966_login_provider_identity"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    op.execute((_SQL / "0967_fast_grant_input_guard.sql").read_text())


def downgrade() -> None:
    op.execute((_SQL / "0967_fast_grant_input_guard_down.sql").read_text())
