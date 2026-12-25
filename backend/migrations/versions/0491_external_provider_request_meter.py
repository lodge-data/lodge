"""Meter external provider requests.

Revision ID: 0491
Revises: 0490
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0491"
down_revision: Union[str, None] = "0490"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD_METRICS = (
    "storage_bytes",
    "compute_ms",
    "llm_tokens_input",
    "llm_tokens_output",
    "api_calls",
    "active_users",
)
_NEW_METRICS = (*_OLD_METRICS, "external_provider_requests")


def _check_clause(metrics: tuple[str, ...]) -> str:
    return "metric IN (" + ",".join(f"'{metric}'" for metric in metrics) + ")"


def upgrade() -> None:
    op.drop_constraint("ck_usage_events_metric", "usage_events", type_="check")
    op.create_check_constraint(
        "ck_usage_events_metric",
        "usage_events",
        _check_clause(_NEW_METRICS),
    )
    op.drop_constraint("ck_tenant_quotas_metric", "tenant_quotas", type_="check")
    op.create_check_constraint(
        "ck_tenant_quotas_metric",
        "tenant_quotas",
        _check_clause(_NEW_METRICS),
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM tenant_quotas WHERE metric = 'external_provider_requests'"
    )
    op.execute(
        "DELETE FROM usage_events WHERE metric = 'external_provider_requests'"
    )
    op.drop_constraint("ck_tenant_quotas_metric", "tenant_quotas", type_="check")
    op.create_check_constraint(
        "ck_tenant_quotas_metric",
        "tenant_quotas",
        _check_clause(_OLD_METRICS),
    )
    op.drop_constraint("ck_usage_events_metric", "usage_events", type_="check")
    op.create_check_constraint(
        "ck_usage_events_metric",
        "usage_events",
        _check_clause(_OLD_METRICS),
    )
