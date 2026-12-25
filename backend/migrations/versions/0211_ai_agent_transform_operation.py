"""ai agent transform operation

Revision ID: 0211
Revises: 0210
Create Date: 2026-05-19 13:00:00.000000

Adds ``operation_kind='ai_agent'`` for first-class managed agent
transforms. The transform row still materializes a primitive asset;
ontology remains downstream of the output DataTable.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0211"
down_revision: Union[str, None] = "0210"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_transform_operation_kind", "transforms", type_="check")
    op.create_check_constraint(
        "ck_transform_operation_kind",
        "transforms",
        "operation_kind IN ('code', 'geocoding', 'web_enrichment', 'network_mapping', 'ai_agent')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transform_operation_kind", "transforms", type_="check")
    op.create_check_constraint(
        "ck_transform_operation_kind",
        "transforms",
        "operation_kind IN ('code', 'geocoding', 'web_enrichment', 'network_mapping')",
    )
