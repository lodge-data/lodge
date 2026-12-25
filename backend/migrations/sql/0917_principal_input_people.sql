-- Every person who holds a role: as a project member, through a group's
-- project role, by a tenant grant, or through a group's tenant grant. A
-- superset is safe here: it only decides whose grants are withdrawn and
-- recomputed, and the recomputation gives back exactly what the rules give.
CREATE FUNCTION lodge_private.role_holders(p_role uuid) RETURNS text[]
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(array_agg(DISTINCT holder), '{}') FROM (
        SELECT m.user_id::text FROM public.project_members m WHERE m.role_id = p_role
        UNION ALL SELECT t.user_id::text FROM public.tenant_role_grants t
            WHERE t.role_id = p_role AND t.user_id IS NOT NULL
        UNION ALL SELECT unnest(lodge_private.group_member_ids(ARRAY(
            SELECT pg.group_id FROM public.project_group_members pg WHERE pg.role_id = p_role
            UNION ALL SELECT t.group_id FROM public.tenant_role_grants t
                WHERE t.role_id = p_role AND t.group_id IS NOT NULL
        )))::text
    ) held(holder)
$fn$;

-- Withdraw these people's rule grants in each project of the changed row's
-- project or tenant where they hold any. The caller queues the refresh.
CREATE FUNCTION lodge_private.revoke_people_rule_grants(
    p_tenant uuid, p_project uuid, p_people text[]
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    held record;
BEGIN
    FOR held IN
        SELECT DISTINCT g.project_id, g.principal_id
        FROM public.projects p
        JOIN public.access_principal_grants g
          ON g.project_id = p.id AND g.principal_kind = 'user' AND g.principal_id = ANY (p_people)
        WHERE (p_project IS NULL OR p.id = p_project)
          AND (p_tenant IS NULL OR p.tenant_id = p_tenant)
        ORDER BY g.project_id, g.principal_id
    LOOP
        PERFORM lodge_private.revoke_rule_grants(held.project_id, 'user', held.principal_id);
    END LOOP;
END
$fn$;

-- Input approvals and mappings: unchanged from 0877.
--
-- People: a change withdraws the grants of the people it reaches, and only
-- theirs. A users row reaches that user. A role reaches its holders, and an
-- update that only renames or relabels it reaches nobody. A group-level row
-- (a group's project role or tenant grant) reaches the group's members. Every
-- other row names its person (user_id or principal_id), or, naming nobody,
-- withdraws the project's rule grants as before. Withdrawing everyone's grants
-- for one person's change left owners and administrators with no governed
-- records until the whole project's refresh finished.
CREATE OR REPLACE FUNCTION lodge_private.on_principal_input_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    cosmetic text[] := ARRAY['name', 'description', 'public_label', 'updated_at'];
    changed jsonb;
    reach text;
    reached text;
    project uuid;
    tenant uuid;
    principal text;
    principal_type text;
    people text[];
    affected record;
    input_row jsonb;
    narrows boolean;
BEGIN
    IF TG_TABLE_NAME IN ('access_input_approvals', 'tabular_ontology_mappings') THEN
        -- An update keeps the row's id, project and rule, so one pass covers OLD and NEW.
        input_row := CASE TG_OP WHEN 'DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
        project := NULLIF(input_row->>'project_id', '')::uuid;
        narrows := TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND CASE TG_TABLE_NAME
            WHEN 'access_input_approvals'
                THEN (to_jsonb(NEW)->'revoked_at') IS DISTINCT FROM (to_jsonb(OLD)->'revoked_at')
            ELSE (to_jsonb(NEW) - 'updated_at') IS DISTINCT FROM (to_jsonb(OLD) - 'updated_at')
        END);
        IF narrows AND TG_TABLE_NAME = 'access_input_approvals' THEN
            PERFORM lodge_private.revoke_input_rule_grants(
                project, ARRAY[(input_row->>'rule_id')::uuid]);
        ELSIF narrows THEN
            PERFORM lodge_private.revoke_input_rule_grants(project, ARRAY(
                SELECT DISTINCT a.rule_id FROM public.access_input_approvals a
                WHERE a.project_id = project AND a.mapping_id = (input_row->>'id')::uuid
                  AND a.completed_at IS NOT NULL AND a.revoked_at IS NULL));
        END IF;
        PERFORM lodge_private.enqueue_principal_work(
            NULLIF(input_row->>'tenant_id', '')::uuid, project, NULL, NULL
        );
        -- A project moved between tenants refreshes under its old tenant too.
        IF TG_OP = 'UPDATE' AND (to_jsonb(OLD)->'tenant_id') IS DISTINCT FROM (input_row->'tenant_id') THEN
            PERFORM lodge_private.enqueue_principal_work(
                NULLIF(to_jsonb(OLD)->>'tenant_id', '')::uuid, project, NULL, NULL
            );
        END IF;
        RETURN NULL;
    END IF;
    IF TG_TABLE_NAME = 'role_definitions' AND TG_OP = 'UPDATE'
        AND (to_jsonb(NEW) - cosmetic) = (to_jsonb(OLD) - cosmetic) THEN
        RETURN NULL;
    END IF;
    FOR changed IN
        SELECT to_jsonb(OLD) WHERE TG_OP IN ('UPDATE', 'DELETE')
        UNION ALL SELECT to_jsonb(NEW) WHERE TG_OP IN ('INSERT', 'UPDATE')
    LOOP
        project := NULLIF(changed->>'project_id', '')::uuid;
        tenant := NULLIF(changed->>'tenant_id', '')::uuid;
        people := CASE
            WHEN TG_TABLE_NAME = 'users' THEN ARRAY[changed->>'id']
            WHEN TG_TABLE_NAME = 'role_definitions'
                THEN lodge_private.role_holders((changed->>'id')::uuid)
            WHEN changed ? 'group_id' AND changed->>'group_id' IS NOT NULL
                AND TG_TABLE_NAME <> 'group_members'
                THEN lodge_private.group_member_ids(ARRAY[(changed->>'group_id')::uuid])::text[]
        END;
        IF people IS NOT NULL THEN
            -- An update that keeps the row's people and place reaches them once.
            reach := format('%s/%s/%s', tenant, project, people);
            IF cardinality(people) = 0 OR reach = reached THEN
                CONTINUE;
            END IF;
            reached := reach;
            PERFORM lodge_private.revoke_people_rule_grants(tenant, project, people);
            -- A user refreshes alone. A role or group can reach many people, so
            -- its projects refresh everyone once, as before, rather than once
            -- per holder in every project.
            IF TG_TABLE_NAME = 'users' THEN
                PERFORM lodge_private.enqueue_principal_work(tenant, NULL, 'user', changed->>'id');
            ELSE
                PERFORM lodge_private.enqueue_principal_work(tenant, project, NULL, NULL);
            END IF;
            CONTINUE;
        END IF;
        principal := coalesce(changed->>'user_id', changed->>'principal_id');
        principal_type := CASE WHEN principal IS NULL THEN NULL
                              ELSE coalesce(changed->>'principal_kind', 'user') END;
        FOR affected IN SELECT p.id FROM public.projects p
            WHERE (project IS NULL OR p.id = project)
              AND (tenant IS NULL OR p.tenant_id = tenant)
        LOOP
            PERFORM lodge_private.revoke_rule_grants(affected.id, principal_type, principal);
        END LOOP;
        PERFORM lodge_private.enqueue_principal_work(tenant, project, principal_type, principal);
    END LOOP;
    RETURN NULL;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.role_holders(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.revoke_people_rule_grants(uuid, uuid, text[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_principal_input_change() FROM PUBLIC;
