"""Apply tombstone record access to writes as well as reads."""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0811"
down_revision = "0810"
branch_labels = None
depends_on = None

_PREDICATE = (
    "((SELECT public.lodge_has_access_principal()) AND ("
    "access_tuple_id IS NULL OR access_tuple_id = ANY (ARRAY("
    "SELECT tuple_id FROM public.principal_visible_tuples))))"
)


def _replace(command: str, check: bool) -> None:
    policy = (
        f"CREATE POLICY lodge_record_access ON entity_tombstones AS RESTRICTIVE FOR {command} "
        f"USING ({_PREDICATE})" + (f" WITH CHECK ({_PREDICATE})" if check else "")
    )
    # Both statements run in one implicit transaction, so no reader sees a missing policy.
    execute_with_lock_retries(
        op, [f"DROP POLICY IF EXISTS lodge_record_access ON entity_tombstones; {policy}"]
    )


def upgrade() -> None:
    _replace("ALL", True)


def downgrade() -> None:
    _replace("SELECT", False)
