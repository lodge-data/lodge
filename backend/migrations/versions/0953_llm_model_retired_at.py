"""Record when a provider stopped offering a catalogued LLM model.

The daily model catalog sync lists each provider's models and disables a row
the provider no longer offers instead of deleting it, because usage and
admission rows name the model. ``retired_at`` marks those rows so a model the
provider offers again is re-enabled, while a row an operator disabled by hand
(``retired_at`` stays NULL) is left as the operator set it.

Revision ID: 0953_llm_model_retired_at
Revises: 0952_growth_trial
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0953_llm_model_retired_at"
down_revision = "0952_growth_trial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        ["ALTER TABLE llm_models ADD COLUMN IF NOT EXISTS retired_at timestamptz"],
    )


def downgrade() -> None:
    execute_with_lock_retries(op, ["ALTER TABLE llm_models DROP COLUMN IF EXISTS retired_at"])
