"""Record the API keys that agent work traces back to.

Adds ``origin_api_key_ids`` (a JSON array of ``api_keys.id`` strings) to the
rows that author or start agent work: conversations, agent tasks, automations
(with their versions, steps and triggers), operation types, operational rules,
pipeline runs and operation runs. A branch merge the agent requests is refused
unless every key in the chain holds ``merge:branches``
(``backend/core/auth/api_key_origin.py``).

Existing rows get ``[]``: work started before this revision cannot be told apart
from work a signed-in person started, and keeps behaving as it did. The column
has a constant default, so adding it is a catalog-only change; each table is its
own short, idempotent step (``execute_with_lock_retries``).

Revision ID: 0620
Revises: 0619
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0620"
down_revision = "0619"
branch_labels = None
depends_on = None

_TABLES = (
    "conversations",
    "workflow_agent_tasks",
    "managed_pipeline_definitions",
    "managed_pipeline_definition_versions",
    "managed_pipeline_nodes",
    "managed_pipeline_triggers",
    "managed_pipeline_runs",
    "ontology_operation_type_definitions",
    "operational_rules",
    "ontology_operation_runs",
)


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS origin_api_key_ids jsonb "
            "NOT NULL DEFAULT '[]'::jsonb"
            for table in _TABLES
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [f"ALTER TABLE {table} DROP COLUMN IF EXISTS origin_api_key_ids" for table in _TABLES],
    )
