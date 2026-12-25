"""Add explicit approved runtime and workload-profile pins to serving profiles."""

from __future__ import annotations

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0495"
down_revision: Union[str, None] = "0494"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "model_serving_profiles",
        sa.Column(
            "runtime_kind", sa.String(length=64), nullable=False, server_default="builtin_tabular"
        ),
    )
    op.add_column(
        "model_serving_profiles",
        sa.Column(
            "workload_profile_name",
            sa.String(length=128),
            nullable=False,
            server_default="Consumption",
        ),
    )
    op.drop_constraint("ck_serving_profile_cpu", "model_serving_profiles", type_="check")
    op.drop_constraint("ck_serving_profile_memory", "model_serving_profiles", type_="check")
    op.create_check_constraint(
        "ck_serving_profile_cpu",
        "model_serving_profiles",
        "cpu_millicores BETWEEN 250 AND 24000",
    )
    op.create_check_constraint(
        "ck_serving_profile_memory",
        "model_serving_profiles",
        "memory_mib BETWEEN 512 AND 220000",
    )
    op.create_check_constraint(
        "ck_serving_profile_runtime_kind",
        "model_serving_profiles",
        "runtime_kind IN ('builtin_tabular','lodge_m2_encoder','lodge_m3_resolver')",
    )


def downgrade() -> None:
    incompatible = op.get_bind().execute(
        sa.text(
            "SELECT count(*) FROM model_serving_profiles "
            "WHERE runtime_kind <> 'builtin_tabular' "
            "OR cpu_millicores > 4000 OR memory_mib > 8192"
        )
    ).scalar_one()
    if incompatible:
        raise RuntimeError("cannot downgrade while custom model-serving profiles exist")
    op.drop_constraint("ck_serving_profile_runtime_kind", "model_serving_profiles", type_="check")
    op.drop_constraint("ck_serving_profile_cpu", "model_serving_profiles", type_="check")
    op.drop_constraint("ck_serving_profile_memory", "model_serving_profiles", type_="check")
    op.create_check_constraint(
        "ck_serving_profile_cpu", "model_serving_profiles", "cpu_millicores BETWEEN 250 AND 4000"
    )
    op.create_check_constraint(
        "ck_serving_profile_memory", "model_serving_profiles", "memory_mib BETWEEN 512 AND 8192"
    )
    op.drop_column("model_serving_profiles", "workload_profile_name")
    op.drop_column("model_serving_profiles", "runtime_kind")
