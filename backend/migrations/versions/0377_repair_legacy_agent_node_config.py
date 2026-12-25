"""Repair legacy output fields stored on agent pipeline nodes.

Revision ID: 0377
Revises: 0376
"""

from alembic import op

revision = "0377"
down_revision = "0376"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE managed_pipeline_nodes
        SET config = CASE
            WHEN config ? 'output_role' AND NOT config ? 'row_output_role'
            THEN
                (config - 'delivery_instruction' - 'output_asset_kind'
                        - 'output_format' - 'output_role')
                || jsonb_build_object('row_output_role', config -> 'output_role')
            ELSE
                config - 'delivery_instruction' - 'output_asset_kind'
                       - 'output_format' - 'output_role'
        END
        WHERE node_type = 'agent_run'
          AND config ?| ARRAY[
              'delivery_instruction',
              'output_asset_kind',
              'output_format',
              'output_role'
          ]
        """
    )


def downgrade() -> None:
    # The removed values duplicate WorkflowAgentTask.output_contract and cannot
    # be reconstructed reliably. ``row_output_role`` remains canonical.
    return None
