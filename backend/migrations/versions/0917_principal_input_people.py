"""A person, role or group change withdraws only the grants of the people it reaches.

The principal-input trigger withdraws grants before queueing their refresh,
and found the person from a user_id or principal_id column. A users row (a
user activated, deactivated, promoted, demoted or moved between tenants) and
a role_definitions row have neither, and a group's project role or tenant
grant names a group, so each of these withdrew every rule grant in the
project: for a tenant user or role, in every project of the tenant, and for a
built-in role, in every project. Owners and administrators then saw no
governed records until the refresh finished, which can take many minutes.

Now a users row withdraws that user's grants, a role change withdraws its
holders' grants (and a rename or relabel withdraws nothing), and a group-level
row withdraws its members' grants. Each person is withdrawn only in projects
where they hold rule grants, then refreshed. The person's own narrowing still
applies at once.
"""

from pathlib import Path

from alembic import op

revision = "0917_principal_input_people"
down_revision = "0916_hosted_app_org_default"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`, as a replacement."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0917_principal_input_people.sql").read_text())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        _function(
            "0877_input_change_grant_scope.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.on_principal_input_change(",
        )
    )
    op.execute("DROP FUNCTION lodge_private.revoke_people_rule_grants(uuid, uuid, text[])")
    op.execute("DROP FUNCTION lodge_private.role_holders(uuid)")
