"""The administrative export carries the columns 0781 and 0783 added.

The export reads only the columns its private manifest names, so a column
added to an exported table stays out of a person's or tenant's export until
the manifest names it. ``users.tour_seen_at`` (0781) is the account's own
product-tour timestamp, exported like its theme and locale preferences.
``ingestion_jobs.pipeline_run_id`` and ``pipeline_node_key`` (0783) record
which pipeline run and step started the job, exported like its connector.
None of them is a credential.

A fresh database already gets them from ``0738_admin_export_manifest.json``;
each append is skipped when the column is already named.
"""

from alembic import op

revision = "0785"
down_revision = "0784"
branch_labels = None
depends_on = None

_ADDED = (
    ("users", "tour_seen_at"),
    ("ingestion_jobs", "pipeline_run_id"),
    ("ingestion_jobs", "pipeline_node_key"),
)


def upgrade() -> None:
    for table_name, column in _ADDED:
        op.execute(
            "UPDATE lodge_private.admin_export_manifest "
            f"SET columns = array_append(columns, '{column}') "
            f"WHERE mode = 'user' AND table_name = '{table_name}' "
            f"AND NOT ('{column}' = ANY(columns))"
        )


def downgrade() -> None:
    for table_name, column in _ADDED:
        op.execute(
            "UPDATE lodge_private.admin_export_manifest "
            f"SET columns = array_remove(columns, '{column}') "
            f"WHERE mode = 'user' AND table_name = '{table_name}'"
        )
