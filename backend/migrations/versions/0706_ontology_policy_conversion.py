"""Retire embedded ``__lodge_policy__`` blocks.

Writes that store a policy block are refused first (a constraint added
without a table scan), then a database that still holds one is refused, then
the constraint is validated without blocking writers. See
``backend/migrations/ontology_policy_conversion.py``.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries
from backend.migrations.ontology_policy_conversion import constraint_steps, refuse_policy_blocks

revision = "0706"
down_revision = "0705"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(op, constraint_steps(validate=False))
    with op.get_context().autocommit_block():
        refuse_policy_blocks(op.get_bind().engine)
    execute_with_lock_retries(op, constraint_steps(validate=True))


def downgrade() -> None:
    raise RuntimeError("Converted ontology policies and their audit evidence must be retained")
