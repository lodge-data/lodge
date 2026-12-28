"""Include active organization memberships in ``principal_readable_projects``.

``0968_tenant_memberships`` separated account identity from organization
access so one account can hold active ``tenant_memberships`` in multiple
organizations. ``lodge_private.readable_project_grants`` still filtered every
grant against ``users.tenant_id = projects.tenant_id``, leaving secondary
organization members absent from ``principal_readable_projects``. Under the
``lodge_project_read`` row-level security policy, reads on project records
returned empty and inserts (such as creating a conversation on project entry)
failed with HTTP 500.

This migration updates ``lodge_private.readable_project_grants`` to admit
grants for any active ``tenant_memberships`` row while keeping ``users.is_admin``
bounded to the user's primary organization (or all organizations when
``users.tenant_id IS NULL``), adds a trigger on ``tenant_memberships`` to keep
``principal_readable_projects`` current on membership changes, and reconciles
existing rows.

Revision ID: 0985_readable_projects_orgs
Revises: 0984_branch_save_locks
"""

from __future__ import annotations

from alembic import op

revision = "0985_readable_projects_orgs"
down_revision = "0984_branch_save_locks"
branch_labels = None
depends_on = None

_VIEW_BODY = """
    SELECT p.owner_id, p.id FROM public.projects p
    UNION
    SELECT pm.user_id, pm.project_id
    FROM public.project_members pm
    JOIN public.role_definitions r ON r.id = pm.role_id
    WHERE r.grants_project_read
    UNION
    SELECT gm.user_id, pgm.project_id
    FROM public.project_group_members pgm
    JOIN public.group_members gm ON gm.group_id = pgm.group_id
    JOIN public.role_definitions r ON r.id = pgm.role_id
    WHERE r.grants_project_read
    UNION
    SELECT trg.user_id, p.id
    FROM public.tenant_role_grants trg
    JOIN public.role_definitions r ON r.id = trg.role_id
    JOIN public.projects p ON p.tenant_id IS NOT DISTINCT FROM trg.tenant_id
    WHERE trg.user_id IS NOT NULL AND r.grants_project_read
    UNION
    SELECT gm.user_id, p.id
    FROM public.tenant_role_grants trg
    JOIN public.group_members gm ON gm.group_id = trg.group_id
    JOIN public.role_definitions r ON r.id = trg.role_id
    JOIN public.projects p ON p.tenant_id IS NOT DISTINCT FROM trg.tenant_id
    WHERE trg.group_id IS NOT NULL AND r.grants_project_read
    UNION
    SELECT trg.user_id, p.id
    FROM public.tenant_role_grants trg
    JOIN public.role_definitions r ON r.id = trg.role_id AND r.builtin AND r.key = 'tenant_admin'
    JOIN public.projects p ON p.tenant_id IS NOT DISTINCT FROM trg.tenant_id
    WHERE trg.user_id IS NOT NULL
    UNION
    SELECT gm.user_id, p.id
    FROM public.tenant_role_grants trg
    JOIN public.group_members gm ON gm.group_id = trg.group_id
    JOIN public.role_definitions r ON r.id = trg.role_id AND r.builtin AND r.key = 'tenant_admin'
    JOIN public.projects p ON p.tenant_id IS NOT DISTINCT FROM trg.tenant_id
    WHERE trg.group_id IS NOT NULL
"""


def upgrade() -> None:
    op.execute(f"""
        CREATE OR REPLACE VIEW lodge_private.readable_project_grants AS
        SELECT p.tenant_id, g.user_id, g.project_id
        FROM (
            SELECT u.id AS user_id, p.id AS project_id
            FROM public.users u CROSS JOIN public.projects p
            WHERE u.is_admin
              AND (u.tenant_id IS NULL OR p.tenant_id IS NULL OR u.tenant_id = p.tenant_id)
            UNION
            {_VIEW_BODY}
        ) g
        JOIN public.projects p ON p.id = g.project_id
        JOIN public.users u ON u.id = g.user_id
        WHERE u.tenant_id IS NULL
           OR p.tenant_id IS NULL
           OR EXISTS (
               SELECT 1
               FROM public.tenant_memberships tm
               WHERE tm.user_id = u.id
                 AND tm.tenant_id = p.tenant_id
                 AND tm.is_active
           );
        REVOKE ALL ON lodge_private.readable_project_grants FROM PUBLIC;
    """)

    op.execute("""
        CREATE OR REPLACE FUNCTION lodge_private.readable_projects_tenant_membership_changed()
        RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                PERFORM lodge_private.sync_readable_projects(ARRAY[OLD.user_id], NULL, true);
            ELSIF TG_OP = 'INSERT' THEN
                IF NEW.is_active THEN
                    PERFORM lodge_private.sync_readable_projects(ARRAY[NEW.user_id], NULL, false);
                END IF;
            ELSIF OLD.user_id IS DISTINCT FROM NEW.user_id
               OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.is_active IS DISTINCT FROM NEW.is_active THEN
                IF OLD.user_id IS DISTINCT FROM NEW.user_id THEN
                    PERFORM lodge_private.sync_readable_projects(ARRAY[OLD.user_id], NULL, true);
                END IF;
                PERFORM lodge_private.sync_readable_projects(
                    ARRAY[NEW.user_id],
                    NULL,
                    OLD.user_id IS DISTINCT FROM NEW.user_id
                        OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
                        OR (OLD.is_active AND NOT NEW.is_active)
                );
            END IF;
            RETURN NULL;
        END
        $fn$;
        REVOKE ALL ON FUNCTION lodge_private.readable_projects_tenant_membership_changed()
            FROM PUBLIC;
        CREATE OR REPLACE TRIGGER lodge_readable_projects
            AFTER INSERT OR UPDATE OR DELETE
            ON tenant_memberships FOR EACH ROW
            EXECUTE FUNCTION lodge_private.readable_projects_tenant_membership_changed();
    """)

    op.execute("SELECT lodge_private.sync_readable_projects(NULL, NULL)")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS lodge_readable_projects ON tenant_memberships")
    op.execute(
        "DROP FUNCTION IF EXISTS lodge_private.readable_projects_tenant_membership_changed()"
    )
    op.execute(f"""
        CREATE OR REPLACE VIEW lodge_private.readable_project_grants AS
        SELECT p.tenant_id, g.user_id, g.project_id
        FROM (
            SELECT u.id AS user_id, p.id AS project_id
            FROM public.users u CROSS JOIN public.projects p
            WHERE u.is_admin
            UNION
            {_VIEW_BODY}
        ) g
        JOIN public.projects p ON p.id = g.project_id
        JOIN public.users u ON u.id = g.user_id
        WHERE u.tenant_id IS NULL OR p.tenant_id IS NULL OR u.tenant_id = p.tenant_id;
        REVOKE ALL ON lodge_private.readable_project_grants FROM PUBLIC;
    """)
    op.execute("SELECT lodge_private.sync_readable_projects(NULL, NULL)")
