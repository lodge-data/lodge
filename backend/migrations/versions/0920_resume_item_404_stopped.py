"""Resume Asana, Jira and Slack connections a missing item stopped as a schema mismatch.

0919 resumed connections a refused item stopped as ``folder_not_found`` or
``permission_drift``. Before it, the classifier shared by the
Asana, Jira and Slack sources mapped every status other than 401, 403, 429
and 5xx to ``schema_mismatch``, so a deleted or unshared project or channel
answering HTTP 404 stopped its connection as a schema mismatch instead. Now
those sources skip that item and sync the rest, so this resumes them
the way a config save does (``resume_connector``).

Only connections whose latest sync failed as a schema mismatch with exactly
that provider answer ("API returned HTTP 404", or 403) are resumed. One
stopped by any other schema mismatch, such as an HTTP 400 for a malformed ID
or a response missing a field, stays stopped.

Revision ID: 0920_resume_item_404_stopped
Revises: 0919_resume_item_stopped
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "0920_resume_item_404_stopped"
down_revision = "0919_resume_item_stopped"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)

RESUME = sa.text(
    """
    UPDATE connector_configs AS c
    SET status = 'active', last_error_kind = NULL, consecutive_failures = 0
    WHERE c.status = 'error'
      AND c.last_error_kind = 'schema_mismatch'
      AND c.connector_type IN ('asana', 'jira', 'slack')
      AND (
        SELECT j.error_message
        FROM ingestion_jobs AS j
        WHERE j.connector_id = c.id AND j.job_type = 'connector_sync'
        ORDER BY j.created_at DESC
        LIMIT 1
      ) ~ '^Connector sync failed: schema_mismatch -- API returned HTTP 40[34]$'
    RETURNING c.id, c.project_id, c.connector_type
    """
)


def resume_item_404_stopped_connectors(connection: sa.Connection) -> list[tuple]:
    """Resume every connection an item's 404 stopped as a schema mismatch."""
    return list(connection.execute(RESUME))


def upgrade() -> None:
    # Warning level so the record of which connections changed state reaches
    # the deploy log whatever its configured level.
    resumed = resume_item_404_stopped_connectors(op.get_bind())
    for connector_id, project_id, connector_type in resumed:
        logger.warning(
            "Resumed %s connector %s in project %s: a missing item no longer stops it",
            connector_type,
            connector_id,
            project_id,
        )
    logger.warning("Resumed %d connectors that an item's HTTP 404 had stopped", len(resumed))


def downgrade() -> None:
    # Data only. Stopping these connections again would only recreate the
    # outage this fixes, and which ones were stopped is in the upgrade log.
    pass
