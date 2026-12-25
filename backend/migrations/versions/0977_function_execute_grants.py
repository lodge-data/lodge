"""Stop granting EXECUTE on owner-rights functions to every database role.

Postgres grants EXECUTE on a new function to PUBLIC unless the migration
revokes it, and 26 ``SECURITY DEFINER`` functions in ``public`` were created
without the revoke. The runtime role holds its own grant (``provision_app_role``
grants it on every deploy), so nothing Lodge runs changes; any other login on
the database can no longer call them.

Roles that hold EXECUTE only through PUBLIC keep what they had only if they are
the runtime role: its grant is written here first, so no request fails between
this migration and provisioning.

Revision ID: 0977_function_execute_grants
Revises: 0976_service_endpoint_owner
"""

from __future__ import annotations

from alembic import op

revision = "0977_function_execute_grants"
down_revision = "0976_service_endpoint_owner"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $do$
        DECLARE fn regprocedure; has_role boolean := to_regrole('lodge_app') IS NOT NULL;
        BEGIN
            FOR fn IN
                SELECT p.oid::regprocedure FROM pg_proc p
                WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef
                  AND has_function_privilege('public', p.oid, 'EXECUTE')
                  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_proc'::regclass
                                  AND d.objid = p.oid AND d.deptype = 'e')
            LOOP
                IF has_role THEN
                    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO %I', fn, 'lodge_app');
                END IF;
                EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC', fn);
            END LOOP;
        END
        $do$
        """
    )


def downgrade() -> None:
    # The grants were an omission; restoring them would only widen access.
    pass
