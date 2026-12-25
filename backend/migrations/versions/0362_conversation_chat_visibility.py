"""Keep automation agent-node transcripts out of user chat discovery.

Revision ID: 0362
Revises: 0361
"""

import sqlalchemy as sa
from alembic import op

revision = "0362"
down_revision = "0361"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "visible_in_chat_list",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
    )
    op.execute(
        sa.text(
            """
            UPDATE conversations AS conversation
            SET visible_in_chat_list = false
            WHERE EXISTS (
                SELECT 1
                FROM workflow_agent_task_run_manifests AS manifest
                WHERE manifest.conversation_id = conversation.id
            )
            OR EXISTS (
                SELECT 1
                FROM managed_pipeline_run_nodes AS run_node
                WHERE run_node.node_type = 'agent_run'
                  AND run_node.counts ->> 'conversation_id' = conversation.id::text
            )
            """
        )
    )
    op.create_index(
        "ix_conversations_project_user_chat_visibility",
        "conversations",
        ["project_id", "user_id", "visible_in_chat_list"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_conversations_project_user_chat_visibility",
        table_name="conversations",
    )
    op.drop_column("conversations", "visible_in_chat_list")
