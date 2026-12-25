"""Require scoped signed authorization for runtime access-administration writes."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0696"
down_revision = "0695"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute((Path(__file__).parents[1] / "sql" / "0696_access_admin_assertions.sql").read_text())


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot remove signed access administration while access tuples exist")
    # Removing the receipt verifier must leave metadata closed to runtime SQL.
    for relation in (
        "access_dimensions",
        "access_keys",
        "access_rules",
        "access_key_authorities",
        "access_principal_links",
        "access_work",
        "principal_verified_claims",
        "access_principal_grants",
        "access_tuples",
    ):
        op.execute(f"DROP POLICY IF EXISTS lodge_access_private ON {relation}")
        op.execute(
            f"CREATE POLICY lodge_access_private ON {relation} AS RESTRICTIVE "
            "FOR SELECT USING (false)"
        )
        if relation not in {"access_principal_grants", "access_tuples"}:
            for action in ("insert", "update", "delete"):
                op.execute(f"DROP POLICY IF EXISTS lodge_access_no_{action} ON {relation}")
                condition = "WITH CHECK (false)" if action == "insert" else "USING (false)"
                if action == "update":
                    condition += " WITH CHECK (false)"
                op.execute(
                    f"CREATE POLICY lodge_access_no_{action} ON {relation} "
                    f"AS RESTRICTIVE FOR {action.upper()} {condition}"
                )
    op.execute("DROP TRIGGER lodge_access_work_command ON access_work")
    op.execute("DROP FUNCTION lodge_private.guard_access_work_command()")
    op.execute("DROP FUNCTION lodge_access_admin_claims_allowed(uuid,text,text)")
    op.execute("DROP FUNCTION lodge_access_admin_write_allowed(uuid,text,text)")
    op.execute("DROP FUNCTION lodge_authorize_access_admin(text,text)")
    op.execute("DROP FUNCTION lodge_private.register_access_authorization(jsonb,text)")
    op.execute("DROP TABLE lodge_private.access_admin_receipts")
