"""Allow governed road-route planning operation adapters.

Revision ID: 0441
Revises: 0440
"""

from __future__ import annotations

from alembic import op

revision = "0441"
down_revision = "0440"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_ontology_operation_type_adapter", "ontology_operation_type_definitions", type_="check"
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email',"
        "'workflow_operation','agent_task','media_comparison','resource_task','route_planning')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_ontology_operation_type_adapter", "ontology_operation_type_definitions", type_="check"
    )
    op.create_check_constraint(
        "ck_ontology_operation_type_adapter",
        "ontology_operation_type_definitions",
        "execution_adapter IN ('noop','notification','webhook','email',"
        "'workflow_operation','agent_task','media_comparison','resource_task')",
    )
