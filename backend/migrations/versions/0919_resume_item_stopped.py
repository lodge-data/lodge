"""Resume connections that one deleted or unshared item stopped.

Earlier, a connection whose chosen Slack channel, Asana or Jira
project, Drive folder, calendar, Postgres table or similar item was deleted
or unshared failed its whole sync, and that refusal stopped the connection
until its owner saved it again. Those sources now skip the one item, name
it on the connection page and in Run health, and sync the rest. This returns
the connections it stopped to service, the same way a config save does
(``resume_connector``), so their pipelines pick them up on their next
trigger with no one having to act.

Only refusals a missing item produced are resumed. A connection stopped by
revoked sign-in, corrupt credentials, or any other problem stays stopped, and
so does one Lodge's own access rules stopped (an organization policy, a
suspended organization, a revoked connection grant): those are stored with
the same kind, but the failed sync's message carries the ``403: `` that
Lodge's access denial prints, which no provider refusal does.
If a resumed connection's problem is not one missing item after all, its
next sync fails the same way and stops it again with the same error.

Revision ID: 0919_resume_item_stopped
Revises: 0918_access_check_confirm_due
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "0919_resume_item_stopped"
down_revision = "0918_access_check_confirm_due"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)

#: Connection types that skip an unreadable chosen item.
ITEM_SKIPPING_TYPES = (
    "asana",
    "bluesky",
    "coingecko",
    "fred",
    "github",
    "gmail",
    "google_calendar",
    "google_drive",
    "jira",
    "openfda",
    "postgres_readonly",
    "reddit",
    "rss_atom",
    "sec_edgar",
    "slack",
    "yahoo_finance",
)
# A refused item stopped those connections as folder_not_found or
# permission_drift; a missing Postgres table stopped one as schema_mismatch.
# The latest sync must exist and must not be a Lodge access denial, whose
# stored message reads "Connector sync failed: <kind> -- 403: <reason>".
RESUME = sa.text(
    """
    UPDATE connector_configs AS c
    SET status = 'active', last_error_kind = NULL, consecutive_failures = 0
    WHERE c.status = 'error'
      AND (
        (c.connector_type IN :types
         AND c.last_error_kind IN ('folder_not_found', 'permission_drift'))
        OR (c.connector_type = 'postgres_readonly' AND c.last_error_kind = 'schema_mismatch')
      )
      AND COALESCE(
        (
          SELECT j.error_message
          FROM ingestion_jobs AS j
          WHERE j.connector_id = c.id AND j.job_type = 'connector_sync'
          ORDER BY j.created_at DESC
          LIMIT 1
        ),
        '-- 403: no sync'
      ) NOT LIKE '%-- 403: %'
    RETURNING c.id, c.project_id, c.connector_type
    """
).bindparams(sa.bindparam("types", expanding=True))


def resume_item_stopped_connectors(connection: sa.Connection) -> list[tuple]:
    """Resume every connection a refused item stopped; return the resumed rows."""
    return list(connection.execute(RESUME, {"types": list(ITEM_SKIPPING_TYPES)}))


def upgrade() -> None:
    # Warning level so the record of which connections changed state reaches
    # the deploy log whatever its configured level.
    resumed = resume_item_stopped_connectors(op.get_bind())
    for connector_id, project_id, connector_type in resumed:
        logger.warning(
            "Resumed %s connector %s in project %s: a refused item no longer stops it",
            connector_type,
            connector_id,
            project_id,
        )
    logger.warning("Resumed %d connectors that one refused item had stopped", len(resumed))


def downgrade() -> None:
    # Data only. Stopping these connections again would only recreate the
    # outage this fixes, and which ones were stopped is in the upgrade log.
    pass
