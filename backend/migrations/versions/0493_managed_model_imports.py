"""managed model imports

Revision ID: 0493
Revises: 0492
Create Date: 2026-08-28 00:00:00.000000

Allows a governed Model Version to represent a separately trained, immutable
Lodge platform model without inventing a project training run. Imported
versions still require content hashes, an approved card, an active release,
and a ready deployment before any runtime can select them.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0493"
down_revision: Union[str, None] = "0492"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "model_versions",
        sa.Column(
            "source_kind",
            sa.String(length=32),
            nullable=False,
            server_default="training_run",
        ),
    )
    op.alter_column("model_versions", "training_run_id", nullable=True)
    op.create_check_constraint(
        "ck_model_versions_source_kind",
        "model_versions",
        "source_kind IN ('training_run','managed_import')",
    )
    op.create_check_constraint(
        "ck_model_versions_source_run",
        "model_versions",
        "(source_kind = 'training_run' AND training_run_id IS NOT NULL) OR "
        "(source_kind = 'managed_import' AND training_run_id IS NULL)",
    )


def downgrade() -> None:
    imported = sa.table(
        "model_versions",
        sa.column("source_kind", sa.String()),
    )
    connection = op.get_bind()
    if connection.execute(
        sa.select(sa.func.count()).select_from(imported).where(
            imported.c.source_kind == "managed_import"
        )
    ).scalar_one():
        raise RuntimeError(
            "cannot downgrade while managed-import model versions exist"
        )
    op.drop_constraint("ck_model_versions_source_run", "model_versions", type_="check")
    op.drop_constraint("ck_model_versions_source_kind", "model_versions", type_="check")
    op.alter_column("model_versions", "training_run_id", nullable=False)
    op.drop_column("model_versions", "source_kind")
