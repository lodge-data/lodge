"""Classify property-facet cache commitments as serving work, preserving usage."""

from alembic import op
from sqlalchemy import text

revision = "0755"
down_revision = "0754b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        text(
            """
            UPDATE usage_admissions
            SET details = jsonb_set(details, '{kind}', '"serving"'::jsonb)
                || '{"serving_class_migration":"0755"}'::jsonb
            WHERE actual IS NULL
              AND metric IN ('compute_ms', 'cpu_ms')
              AND details->>'kind' = 'job'
              AND details->>'actor' = 'refresh_property_facet_summary_actor'
            """
        )
    )


def downgrade() -> None:
    op.execute(
        text(
            """
            UPDATE usage_admissions
            SET details = jsonb_set(details - 'serving_class_migration',
                                    '{kind}', '"job"'::jsonb)
            WHERE details->>'serving_class_migration' = '0755'
            """
        )
    )
