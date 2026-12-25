"""Allow the email execution adapter and email writeback target kind.

Ontology operation types gain an ``email`` execution adapter (Resend-backed
outbound email; the API key lives in the encrypted tenant-secrets store, not
in adapter_config). Managed-pipeline notification writebacks gain an
``email`` target kind for the notification node's email destination.

Revision ID: 0346
Revises: 0345
"""

from alembic import op

revision = "0347"
down_revision = "0346"
branch_labels = None
depends_on = None

_ADAPTER_TABLE = "ontology_operation_type_definitions"
_ADAPTER_CONSTRAINT = "ck_ontology_operation_type_adapter"
_TARGET_TABLE = "managed_pipeline_writeback_effects"
_TARGET_CONSTRAINT = "ck_managed_pipeline_writeback_target_kind"


def upgrade() -> None:
    op.drop_constraint(_ADAPTER_CONSTRAINT, _ADAPTER_TABLE, type_="check")
    op.create_check_constraint(
        _ADAPTER_CONSTRAINT,
        _ADAPTER_TABLE,
        "execution_adapter IN ('noop','notification','webhook','email')",
    )
    op.drop_constraint(_TARGET_CONSTRAINT, _TARGET_TABLE, type_="check")
    op.create_check_constraint(
        _TARGET_CONSTRAINT,
        _TARGET_TABLE,
        "target_kind IN ('notification','alert_channel','webhook_subscription','email')",
    )


def downgrade() -> None:
    op.drop_constraint(_TARGET_CONSTRAINT, _TARGET_TABLE, type_="check")
    op.create_check_constraint(
        _TARGET_CONSTRAINT,
        _TARGET_TABLE,
        "target_kind IN ('notification','alert_channel','webhook_subscription')",
    )
    op.drop_constraint(_ADAPTER_CONSTRAINT, _ADAPTER_TABLE, type_="check")
    op.create_check_constraint(
        _ADAPTER_CONSTRAINT,
        _ADAPTER_TABLE,
        "execution_adapter IN ('noop','notification','webhook')",
    )
