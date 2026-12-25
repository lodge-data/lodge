"""Add tenant-attributed PostgreSQL storage metering.

Revision ID: 0569
Revises: 0568
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0569"
down_revision: Union[str, None] = "0568"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD_METRICS = (
    "storage_bytes",
    "compute_ms",
    "llm_tokens_input",
    "llm_tokens_output",
    "api_calls",
    "active_users",
    "external_provider_requests",
)
_NEW_METRICS = (_OLD_METRICS[0], "database_bytes", *_OLD_METRICS[1:])


def _check_clause(metrics: tuple[str, ...]) -> str:
    return "metric IN (" + ",".join(f"'{metric}'" for metric in metrics) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_usage_events_metric", "usage_events", type_="check")
    op.create_check_constraint(
        "ck_usage_events_metric", "usage_events", _check_clause(_NEW_METRICS)
    )
    op.drop_constraint("ck_tenant_quotas_metric", "tenant_quotas", type_="check")
    op.create_check_constraint(
        "ck_tenant_quotas_metric", "tenant_quotas", _check_clause(_NEW_METRICS)
    )


def downgrade() -> None:
    op.execute("DELETE FROM tenant_quotas WHERE metric = 'database_bytes'")
    op.execute("DELETE FROM usage_events WHERE metric = 'database_bytes'")
    op.drop_constraint("ck_tenant_quotas_metric", "tenant_quotas", type_="check")
    op.create_check_constraint(
        "ck_tenant_quotas_metric", "tenant_quotas", _check_clause(_OLD_METRICS)
    )
    op.drop_constraint("ck_usage_events_metric", "usage_events", type_="check")
    op.create_check_constraint(
        "ck_usage_events_metric", "usage_events", _check_clause(_OLD_METRICS)
    )
