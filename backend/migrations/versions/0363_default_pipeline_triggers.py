"""Ensure every managed pipeline has a trigger.

Revision ID: 0363
Revises: 0362
"""

from __future__ import annotations

from alembic import op

revision = "0363"
down_revision = "0362"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM managed_pipeline_triggers AS webhook
        USING managed_pipeline_definitions AS definition
        WHERE webhook.definition_id = definition.id
          AND definition.workspace_kind = 'workflow_automation'
          AND webhook.trigger_key = 'webhook'
          AND webhook.trigger_type = 'webhook'
          AND webhook.display_name = 'External webhook'
          AND webhook.config = '{
              "test_payload": {},
              "payload_schema": {
                  "type": "object",
                  "properties": {},
                  "additionalProperties": true
              },
              "rate_limit_per_minute": 120
          }'::jsonb
          AND NOT EXISTS (
              SELECT 1
              FROM managed_pipeline_external_trigger_credentials AS credential
              WHERE credential.trigger_id = webhook.id
          )
          AND NOT EXISTS (
              SELECT 1
              FROM managed_pipeline_external_trigger_deliveries AS delivery
              WHERE delivery.trigger_id = webhook.id
          )
          AND EXISTS (
              SELECT 1
              FROM managed_pipeline_triggers AS manual
              WHERE manual.definition_id = definition.id
                AND manual.trigger_type = 'manual'
          )
        """
    )
    op.execute(
        """
        INSERT INTO managed_pipeline_triggers (
            id,
            created_at,
            updated_at,
            tenant_id,
            definition_id,
            project_id,
            trigger_key,
            trigger_type,
            display_name,
            config,
            enabled,
            last_fire_at,
            next_fire_at
        )
        SELECT
            gen_random_uuid(),
            now(),
            now(),
            definition.tenant_id,
            definition.id,
            definition.project_id,
            'manual',
            'manual',
            'Trigger',
            '{"system_default": true}'::jsonb,
            true,
            NULL,
            NULL
        FROM managed_pipeline_definitions AS definition
        WHERE NOT EXISTS (
            SELECT 1
            FROM managed_pipeline_triggers AS trigger
            WHERE trigger.definition_id = definition.id
        )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM managed_pipeline_triggers
        WHERE trigger_key = 'manual'
          AND trigger_type = 'manual'
          AND display_name = 'Trigger'
          AND config = '{"system_default": true}'::jsonb
        """
    )
