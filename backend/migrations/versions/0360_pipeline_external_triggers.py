"""Add secure inbound managed-pipeline trigger credentials and deliveries.

Revision ID: 0360
Revises: 0359
"""

from __future__ import annotations

from alembic import op

revision = "0360"
down_revision = "0359"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE managed_pipeline_external_trigger_credentials (
            id uuid PRIMARY KEY,
            tenant_id uuid NULL,
            trigger_id uuid NOT NULL REFERENCES managed_pipeline_triggers(id) ON DELETE CASCADE,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            secret_encrypted text NOT NULL,
            secret_hint varchar(16) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_pipeline_external_trigger_credential UNIQUE (trigger_id)
        );
        CREATE INDEX ix_pipeline_external_trigger_credentials_trigger_id
            ON managed_pipeline_external_trigger_credentials(trigger_id);
        CREATE INDEX ix_pipeline_external_trigger_credentials_project
            ON managed_pipeline_external_trigger_credentials(tenant_id, project_id);

        CREATE TABLE managed_pipeline_external_trigger_deliveries (
            id uuid PRIMARY KEY,
            tenant_id uuid NULL,
            trigger_id uuid NOT NULL REFERENCES managed_pipeline_triggers(id) ON DELETE RESTRICT,
            definition_id uuid NOT NULL
                REFERENCES managed_pipeline_definitions(id) ON DELETE RESTRICT,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            run_id uuid NULL REFERENCES managed_pipeline_runs(id) ON DELETE SET NULL,
            event_id varchar(180) NOT NULL,
            payload jsonb NOT NULL,
            payload_sha256 varchar(64) NOT NULL,
            status varchar(32) NOT NULL DEFAULT 'accepted',
            error text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_pipeline_external_trigger_event UNIQUE (trigger_id, event_id),
            CONSTRAINT ck_pipeline_external_trigger_delivery_status
                CHECK (status IN ('accepted','enqueued','failed'))
        );
        CREATE INDEX ix_pipeline_external_trigger_deliveries_trigger_id
            ON managed_pipeline_external_trigger_deliveries(trigger_id);
        CREATE INDEX ix_pipeline_external_trigger_deliveries_definition_id
            ON managed_pipeline_external_trigger_deliveries(definition_id);
        CREATE INDEX ix_pipeline_external_trigger_deliveries_run_id
            ON managed_pipeline_external_trigger_deliveries(run_id);
        CREATE INDEX ix_pipeline_external_trigger_deliveries_trigger
            ON managed_pipeline_external_trigger_deliveries(trigger_id, created_at);
        CREATE INDEX ix_pipeline_external_trigger_deliveries_project
            ON managed_pipeline_external_trigger_deliveries(tenant_id, project_id, created_at);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE managed_pipeline_external_trigger_deliveries")
    op.execute("DROP TABLE managed_pipeline_external_trigger_credentials")
