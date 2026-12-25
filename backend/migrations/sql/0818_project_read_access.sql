-- The projects each person may read, kept by triggers on the rows that decide it.
--
-- Postgres already enforces the tenant and a record's access tuple. This table
-- adds the third input, project read, so a read that reaches a project without
-- the application's check still cannot return its rows. Rows are written only
-- by the SECURITY DEFINER functions below and read through the caller's own
-- principal, the way principal_visible_tuples is.

CREATE TABLE IF NOT EXISTS principal_readable_projects (
    tenant_id uuid,
    principal_kind text NOT NULL,
    principal_id text NOT NULL,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    PRIMARY KEY (principal_kind, principal_id, project_id)
);
CREATE INDEX IF NOT EXISTS ix_principal_readable_projects_project
    ON principal_readable_projects(project_id);

-- Every (person, project) pair the application's resolver admits for project.read:
-- an administrator, the owner, a member or group member whose role reads, and a
-- tenant-wide role held directly or through a group. A person never reaches a
-- project of another tenant. Roles carry grants_project_read, which the role
-- service derives from the capability set, so this view and the resolver cannot
-- disagree about what a role reads.
CREATE OR REPLACE VIEW lodge_private.readable_project_grants AS
SELECT p.tenant_id, g.user_id, g.project_id
FROM (
    SELECT u.id AS user_id, p.id AS project_id
    FROM public.users u CROSS JOIN public.projects p
    WHERE u.is_admin
    UNION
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
    -- A tenant administrator role keeps what users.is_admin gives: the tenant's
    -- administration reads and changes records in every project.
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
) g
JOIN public.projects p ON p.id = g.project_id
JOIN public.users u ON u.id = g.user_id
WHERE u.tenant_id IS NULL OR p.tenant_id IS NULL OR u.tenant_id = p.tenant_id;
REVOKE ALL ON lodge_private.readable_project_grants FROM PUBLIC;

-- Brings the stored rows for the named people and projects in line with the view.
-- NULL leaves that axis unrestricted, so (NULL, NULL) reconciles everything.
-- A change that can take access away (p_revokes) runs one at a time through the
-- advisory lock: two concurrent revocations of different paths to the same
-- project would otherwise each see the other path still in place and leave the
-- row behind. A change that only adds access takes no lock, so creating a
-- project or adding a member never waits on another open transaction.
CREATE OR REPLACE FUNCTION lodge_private.sync_readable_projects(
    p_users uuid[], p_projects uuid[], p_revokes boolean DEFAULT true)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_revokes THEN
        PERFORM pg_advisory_xact_lock(hashtextextended('principal_readable_projects', 1963));
    END IF;
    DELETE FROM public.principal_readable_projects r
    WHERE r.principal_kind = 'user'
      AND (p_users IS NULL OR r.principal_id = ANY (ARRAY(SELECT x::text FROM unnest(p_users) x)))
      AND (p_projects IS NULL OR r.project_id = ANY (p_projects))
      AND NOT EXISTS (
          SELECT 1 FROM lodge_private.readable_project_grants g
          WHERE g.user_id::text = r.principal_id AND g.project_id = r.project_id
      );
    INSERT INTO public.principal_readable_projects
        (tenant_id, principal_kind, principal_id, project_id)
    SELECT g.tenant_id, 'user', g.user_id::text, g.project_id
    FROM lodge_private.readable_project_grants g
    WHERE (p_users IS NULL OR g.user_id = ANY (p_users))
      AND (p_projects IS NULL OR g.project_id = ANY (p_projects))
    ON CONFLICT DO NOTHING;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.group_member_ids(p_groups uuid[]) RETURNS uuid[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(array_agg(DISTINCT user_id), '{}')
    FROM public.group_members WHERE group_id = ANY (p_groups)
$fn$;

-- project_members: a member's own project.
CREATE OR REPLACE FUNCTION lodge_private.readable_projects_member_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM lodge_private.sync_readable_projects(
            ARRAY[OLD.user_id], ARRAY[OLD.project_id]);
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') THEN
        PERFORM lodge_private.sync_readable_projects(
            ARRAY[NEW.user_id], ARRAY[NEW.project_id], TG_OP = 'UPDATE');
    END IF;
    RETURN NULL;
END
$fn$;

-- group_members: one person, every project their groups reach.
CREATE OR REPLACE FUNCTION lodge_private.readable_projects_group_member_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM lodge_private.sync_readable_projects(ARRAY[OLD.user_id], NULL);
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') THEN
        PERFORM lodge_private.sync_readable_projects(ARRAY[NEW.user_id], NULL, TG_OP = 'UPDATE');
    END IF;
    RETURN NULL;
END
$fn$;

-- project_group_members: one project, everyone its groups reach.
CREATE OR REPLACE FUNCTION lodge_private.readable_projects_project_group_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM lodge_private.sync_readable_projects(NULL, ARRAY[OLD.project_id]);
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') THEN
        PERFORM lodge_private.sync_readable_projects(NULL, ARRAY[NEW.project_id], TG_OP = 'UPDATE');
    END IF;
    RETURN NULL;
END
$fn$;

-- tenant_role_grants: the person, or every member of the group, in every project of the tenant.
CREATE OR REPLACE FUNCTION lodge_private.readable_projects_tenant_grant_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        PERFORM lodge_private.sync_readable_projects(
            CASE WHEN OLD.user_id IS NOT NULL THEN ARRAY[OLD.user_id]
                 ELSE lodge_private.group_member_ids(ARRAY[OLD.group_id]) END, NULL);
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') THEN
        PERFORM lodge_private.sync_readable_projects(
            CASE WHEN NEW.user_id IS NOT NULL THEN ARRAY[NEW.user_id]
                 ELSE lodge_private.group_member_ids(ARRAY[NEW.group_id]) END, NULL, TG_OP = 'UPDATE');
    END IF;
    RETURN NULL;
END
$fn$;

-- role_definitions: a role that starts or stops reading changes every holder.
CREATE OR REPLACE FUNCTION lodge_private.readable_projects_role_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    projects uuid[];
    holders uuid[];
BEGIN
    SELECT coalesce(array_agg(DISTINCT project_id), '{}') INTO projects FROM (
        SELECT project_id FROM public.project_members WHERE role_id = NEW.id
        UNION ALL
        SELECT project_id FROM public.project_group_members WHERE role_id = NEW.id
    ) held;
    SELECT coalesce(array_agg(DISTINCT user_id), '{}') INTO holders FROM (
        SELECT user_id FROM public.tenant_role_grants
            WHERE role_id = NEW.id AND user_id IS NOT NULL
        UNION ALL
        SELECT gm.user_id FROM public.tenant_role_grants trg
            JOIN public.group_members gm ON gm.group_id = trg.group_id
            WHERE trg.role_id = NEW.id
    ) held;
    PERFORM lodge_private.sync_readable_projects(NULL, projects);
    PERFORM lodge_private.sync_readable_projects(holders, NULL);
    RETURN NULL;
END
$fn$;

-- users: an administrator reads every project of their tenant, and a person's tenant bounds the rest.
CREATE OR REPLACE FUNCTION lodge_private.readable_projects_user_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.sync_readable_projects(
        ARRAY[CASE WHEN TG_OP = 'DELETE' THEN OLD.id ELSE NEW.id END], NULL, TG_OP <> 'INSERT');
    RETURN NULL;
END
$fn$;

-- projects: a new or moved project, and a change of owner.
CREATE OR REPLACE FUNCTION lodge_private.readable_projects_project_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.sync_readable_projects(NULL, ARRAY[NEW.id], TG_OP = 'UPDATE');
    IF TG_OP = 'UPDATE' THEN
        UPDATE public.principal_readable_projects SET tenant_id = NEW.tenant_id
        WHERE project_id = NEW.id AND tenant_id IS DISTINCT FROM NEW.tenant_id;
    END IF;
    RETURN NULL;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.sync_readable_projects(uuid[], uuid[], boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.group_member_ids(uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.readable_projects_member_changed() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.readable_projects_group_member_changed() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.readable_projects_project_group_changed() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.readable_projects_tenant_grant_changed() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.readable_projects_role_changed() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.readable_projects_user_changed() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.readable_projects_project_changed() FROM PUBLIC;

CREATE OR REPLACE TRIGGER lodge_readable_projects AFTER INSERT OR UPDATE OR DELETE
    ON project_members FOR EACH ROW
    EXECUTE FUNCTION lodge_private.readable_projects_member_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects AFTER INSERT OR UPDATE OR DELETE
    ON group_members FOR EACH ROW
    EXECUTE FUNCTION lodge_private.readable_projects_group_member_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects AFTER INSERT OR UPDATE OR DELETE
    ON project_group_members FOR EACH ROW
    EXECUTE FUNCTION lodge_private.readable_projects_project_group_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects AFTER INSERT OR UPDATE OR DELETE
    ON tenant_role_grants FOR EACH ROW
    EXECUTE FUNCTION lodge_private.readable_projects_tenant_grant_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects AFTER UPDATE
    ON role_definitions FOR EACH ROW
    WHEN (OLD.grants_project_read IS DISTINCT FROM NEW.grants_project_read)
    EXECUTE FUNCTION lodge_private.readable_projects_role_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects_inserted AFTER INSERT
    ON users FOR EACH ROW
    WHEN (NEW.is_admin)
    EXECUTE FUNCTION lodge_private.readable_projects_user_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects_updated AFTER UPDATE
    ON users FOR EACH ROW
    WHEN (OLD.is_admin IS DISTINCT FROM NEW.is_admin
          OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id)
    EXECUTE FUNCTION lodge_private.readable_projects_user_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects_deleted AFTER DELETE
    ON users FOR EACH ROW
    EXECUTE FUNCTION lodge_private.readable_projects_user_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects_inserted AFTER INSERT
    ON projects FOR EACH ROW
    EXECUTE FUNCTION lodge_private.readable_projects_project_changed();
CREATE OR REPLACE TRIGGER lodge_readable_projects_updated AFTER UPDATE
    ON projects FOR EACH ROW
    WHEN (OLD.owner_id IS DISTINCT FROM NEW.owner_id
          OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id)
    EXECUTE FUNCTION lodge_private.readable_projects_project_changed();

ALTER TABLE principal_readable_projects ENABLE ROW LEVEL SECURITY;
-- Only the functions above write: restrictive policies keep the runtime role
-- out even when provisioning grants it table privileges.
DO $block$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
                   AND tablename = 'principal_readable_projects') THEN
        CREATE POLICY lodge_access_no_insert ON principal_readable_projects AS RESTRICTIVE
            FOR INSERT WITH CHECK (false);
        CREATE POLICY lodge_access_no_update ON principal_readable_projects AS RESTRICTIVE
            FOR UPDATE USING (false) WITH CHECK (false);
        CREATE POLICY lodge_access_no_delete ON principal_readable_projects AS RESTRICTIVE
            FOR DELETE USING (false);
        CREATE POLICY lodge_access_self ON principal_readable_projects AS RESTRICTIVE
            FOR SELECT USING (
                principal_kind = (SELECT current_setting('lodge.principal_kind', true))
                AND principal_id = (SELECT current_setting('lodge.principal_id', true))
            );
        CREATE POLICY lodge_tenant_isolation ON principal_readable_projects AS PERMISSIVE
            FOR ALL USING (
                (SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '')
                OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
                OR (tenant_id IS NULL AND project_id = ANY (ARRAY(
                    SELECT owned.id FROM projects owned
                    WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
                       OR owned.tenant_id IS NULL)))
            ) WITH CHECK (
                (SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '')
                OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
                OR (tenant_id IS NULL AND project_id = ANY (ARRAY(
                    SELECT owned.id FROM projects owned
                    WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
                       OR owned.tenant_id IS NULL)))
            );
    END IF;
END
$block$;
ALTER TABLE principal_readable_projects ALTER COLUMN tenant_id
    SET DEFAULT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
