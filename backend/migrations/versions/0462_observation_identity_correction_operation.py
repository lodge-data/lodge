"""Add the observation identity correction operation adapter."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0462"
down_revision: Union[str, None] = "0461"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONSTRAINT = "ck_ontology_operation_type_adapter"
_BEFORE = (
    "execution_adapter IN ('noop','notification','webhook','email','function','agent_task',"
    "'media_comparison','resource_task','route_planning')"
)
_AFTER = (
    "execution_adapter IN ('noop','notification','webhook','email','function','agent_task',"
    "'media_comparison','observation_identity_correction','resource_task','route_planning')"
)


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "ontology_operation_type_definitions", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "ontology_operation_type_definitions",
        _AFTER,
    )


def downgrade() -> None:
    existing = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM ontology_operation_type_definitions "
                "WHERE execution_adapter = 'observation_identity_correction' LIMIT 1"
            )
        )
        .first()
    )
    if existing is not None:
        raise RuntimeError(
            "Cannot downgrade while observation identity correction operation types exist"
        )
    op.drop_constraint(_CONSTRAINT, "ontology_operation_type_definitions", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "ontology_operation_type_definitions",
        _BEFORE,
    )
