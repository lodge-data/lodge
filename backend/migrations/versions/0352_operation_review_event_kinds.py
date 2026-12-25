"""Allow reviewer edit + request-revision operation event kinds.

Revision ID: 0352
Revises: 0351
"""

from __future__ import annotations

from alembic import op

revision = "0352"
down_revision = "0351"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_ontology_operation_event_kind"
_TABLE = "ontology_operation_events"

# Superset of the prior allowed kinds plus the two review-time kinds:
#   ``edited``            - a reviewer changed a pending run's parameters or the
#                           target entity's properties before deciding.
#   ``revision_requested`` - the reviewer sent the target back for revision
#                           (state move + terminate the run).
_NEW_KINDS = (
    "created",
    "validated",
    "approval_requested",
    "approved",
    "cancelled",
    "executing",
    "succeeded",
    "failed",
    "rollback",
    "correction",
    "edited",
    "revision_requested",
)
_OLD_KINDS = (
    "created",
    "validated",
    "approval_requested",
    "approved",
    "cancelled",
    "executing",
    "succeeded",
    "failed",
    "rollback",
    "correction",
)


def _kind_in(kinds: tuple[str, ...]) -> str:
    joined = ",".join(f"'{kind}'" for kind in kinds)
    return f"kind IN ({joined})"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _kind_in(_NEW_KINDS))


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(_CONSTRAINT, _TABLE, _kind_in(_OLD_KINDS))
