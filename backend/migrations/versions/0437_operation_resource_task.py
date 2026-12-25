"""Allow governed resource-task operation adapters."""

from __future__ import annotations

from alembic import op

revision = "0437"
down_revision = "0436"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email',"
        "'workflow_operation','agent_task','media_comparison','resource_task')",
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
        "execution_adapter IN ('noop','notification','webhook','email',"
        "'workflow_operation','agent_task','media_comparison')",
    )
