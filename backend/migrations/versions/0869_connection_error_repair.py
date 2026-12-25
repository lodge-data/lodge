"""Repair connection error states that the code that wrote them got wrong.

Two kinds of stored state are corrected, each by reading the failed sync the
connection already recorded:

- A Google connection (Drive, Gmail, Workspace directory) whose last sync was
  refused with a quota reason was stored as ``permission_drift``, a terminal
  error, because Google reports quota limits as HTTP 403. Such a connection is
  held until someone retests it, though nothing about its access changed. It
  becomes what the corrected classifier records for that refusal: a
  ``rate_limited`` failure on an active connection, so its pipelines sync it
  again on their next tick.
- A connection in error with no ``last_error_kind`` lost its reason when its
  credentials were replaced without a test. It takes the error kind of its
  newest failed sync, or ``unknown`` when none recorded one, and the time of
  that failure.

The downgrade leaves the rows as they are: the previous values were wrong.

Revision ID: 0869_connection_error_repair
Revises: 0868_run_attention_dismissals
"""

import sqlalchemy as sa
from alembic import op

revision = "0869_connection_error_repair"
down_revision = "0868_run_attention_dismissals"
branch_labels = None
depends_on = None

# Reason codes and wording Google uses for quota and rate limits, as they
# appear in a stored HttpError message. Mirrors GOOGLE_RATE_LIMIT_REASONS.
_GOOGLE_QUOTA_PATTERN = (
    r"(userRateLimitExceeded|rateLimitExceeded|RATE_LIMIT_EXCEEDED|quotaExceeded"
    r"|[Qq]uota exceeded)"
)

_RECLASSIFY_GOOGLE_QUOTA = sa.text(
    """
    UPDATE connector_configs AS c
    SET status = 'active', last_error_kind = 'rate_limited'
    WHERE c.status = 'error'
      AND c.last_error_kind = 'permission_drift'
      AND c.connector_type IN ('google_drive', 'gmail', 'google_directory')
      AND (
          SELECT j.error_message
          FROM ingestion_jobs AS j
          WHERE j.connector_id = c.id AND j.job_type = 'connector_sync'
          ORDER BY j.created_at DESC
          LIMIT 1
      ) ~ :pattern
    """
)

_RESTORE_MISSING_REASON = sa.text(
    """
    UPDATE connector_configs AS c
    SET last_error_kind = COALESCE(f.kind, 'unknown'),
        last_error_at = COALESCE(c.last_error_at, f.failed_at, c.updated_at)
    FROM connector_configs AS target
    LEFT JOIN LATERAL (
        SELECT j.result_details ->> 'error_kind' AS kind,
               COALESCE(j.completed_at, j.created_at) AS failed_at
        FROM ingestion_jobs AS j
        WHERE j.connector_id = target.id
          AND j.job_type = 'connector_sync'
          AND j.status = 'failed'
          AND j.result_details ->> 'error_kind' IS NOT NULL
        ORDER BY j.created_at DESC
        LIMIT 1
    ) AS f ON true
    WHERE target.id = c.id AND c.status = 'error' AND c.last_error_kind IS NULL
    """
)


def upgrade() -> None:
    op.execute(_RECLASSIFY_GOOGLE_QUOTA.bindparams(pattern=_GOOGLE_QUOTA_PATTERN))
    op.execute(_RESTORE_MISSING_REASON)


def downgrade() -> None:
    pass
