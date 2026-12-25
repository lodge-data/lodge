"""Add the signed, tenant-confined administrative export exception."""

import json
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0738"
down_revision = "0721"
branch_labels = None
depends_on = None


def upgrade() -> None:
    directory = Path(__file__).parents[1] / "sql"
    op.execute((directory / "0738_admin_export_receiver.sql").read_text())
    op.get_bind().execute(
        text(
            "INSERT INTO lodge_private.admin_export_manifest "
            "(mode,position,label,table_name,filter_column,columns,aliases,has_tenant,query_kind) "
            "SELECT mode,position,label,table_name,filter_column,columns,aliases,"
            "has_tenant,query_kind "
            "FROM jsonb_to_recordset(CAST(:manifest AS jsonb)) AS m("
            "mode text,position integer,label text,table_name text,filter_column text,"
            "columns text[],aliases jsonb,has_tenant boolean,query_kind text)"
        ),
        {
            "manifest": json.dumps(
                json.loads((directory / "0738_admin_export_manifest.json").read_text())
            )
        },
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION lodge_admin_export(text,text)")
    op.execute("DROP FUNCTION lodge_private.admin_user_export_authorized(uuid,uuid)")
    op.execute("DROP TABLE lodge_private.admin_export_manifest")
