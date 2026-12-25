"""Agents and functions can back an operation, and a run can be cancelled.

Operations could only noop, notify, webhook, or email. Judgment work therefore
had nowhere to live except a pipeline's agent_run node, which is why pulling
operations out of pipelines would have stranded it.

``cancel_requested_at`` is what makes cancellation cooperative rather than a
race: a worker checks it between steps, and terminal transitions
compare-and-set on the prior status so a run cancelled mid-flight cannot later
be flipped to succeeded by a worker that finished afterwards.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0425"
down_revision = "0424"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_operation_runs",
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.drop_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email',"
        "'workflow_operation','agent_task')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email')",
    )
    op.drop_column("ontology_operation_runs", "cancel_requested_at")
