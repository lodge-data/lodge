"""Persist tenant runner capabilities and inference lease fencing."""

from alembic import op

revision = "0752a"
down_revision = "0752"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table, column in (
        ("model_compute_runners", "inference_state"),
        ("model_inference_requests", "routing_state"),
    ):
        op.execute(
            f"ALTER TABLE public.{table} ADD COLUMN {column} jsonb NOT NULL DEFAULT '{{}}'::jsonb"
        )


def downgrade() -> None:
    op.drop_column("model_inference_requests", "routing_state")
    op.drop_column("model_compute_runners", "inference_state")
