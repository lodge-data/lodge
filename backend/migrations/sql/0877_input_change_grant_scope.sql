-- Whether a grant rule's result depends on approved record content: the
-- records linked to a person, or values read from those records. Role,
-- capability, group, claim and direct rules with constant or whole-dimension
-- scopes read no records, so no input approval or mapping can change them.
CREATE FUNCTION lodge_private.grant_rule_reads_inputs(p_definition jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT jsonb_path_exists(p_definition,
        '$.** ? (@.source == "linked_entity" || @.source == "field" || @.source == "identifier"
                 || @.source == "record_id" || @.source == "related")')
$fn$;

-- Withdraw the grants of the named rules that read approved inputs.
CREATE FUNCTION lodge_private.revoke_input_rule_grants(p_project uuid, p_rules uuid[])
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_project IS NULL OR p_rules IS NULL OR cardinality(p_rules) = 0 THEN
        RETURN;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    DELETE FROM public.access_principal_grants g
    USING public.access_rules r
    WHERE g.project_id = p_project AND g.source_id = r.id
      AND r.id = ANY(p_rules) AND r.project_id = p_project AND r.kind = 'grant'
      AND lodge_private.grant_rule_reads_inputs(r.definition);
END
$fn$;

-- Inserting or completing an input approval only admits more inputs, so no
-- current grant can be stale because of it; the refresh it queues adds what
-- it admits. (guard_input_approval_identity keeps every other approval column
-- immutable.) Revoking or deleting an approval, or changing or deleting a
-- mapping that an approval pinned, can narrow only the grants of rules that
-- read approved inputs: the approval's own rule, or the rules approved from
-- that mapping. Those are withdrawn first. A mapping update that only touches
-- updated_at changes nothing an approval pinned. Grants from rules that read
-- no records stay in force. Membership, role, group, claim and authority
-- changes still withdraw the affected person's (or the whole project's) rule
-- grants first.
CREATE OR REPLACE FUNCTION lodge_private.on_principal_input_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    changed jsonb;
    project uuid;
    principal text;
    principal_type text;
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
    FOR changed IN
        SELECT to_jsonb(OLD) WHERE TG_OP IN ('UPDATE', 'DELETE')
        UNION ALL SELECT to_jsonb(NEW) WHERE TG_OP IN ('INSERT', 'UPDATE')
    LOOP
        project := NULLIF(changed->>'project_id', '')::uuid;
        principal := coalesce(changed->>'user_id', changed->>'principal_id');
        IF changed ? 'group_id' AND changed->>'group_id' IS NOT NULL
            AND TG_TABLE_NAME <> 'group_members' THEN
            principal := NULL;
        END IF;
        principal_type := CASE WHEN principal IS NULL THEN NULL
                              ELSE coalesce(changed->>'principal_kind', 'user') END;
        FOR affected IN SELECT p.id FROM public.projects p
            WHERE (project IS NULL OR p.id = project)
              AND (NULLIF(changed->>'tenant_id', '') IS NULL
                   OR p.tenant_id = (changed->>'tenant_id')::uuid)
        LOOP
            PERFORM lodge_private.revoke_rule_grants(affected.id, principal_type, principal);
        END LOOP;
        PERFORM lodge_private.enqueue_principal_work(
            NULLIF(changed->>'tenant_id', '')::uuid, project, principal_type, principal
        );
    END LOOP;
    RETURN NULL;
END
$fn$;

-- Revoking an approval withdraws its rule's grants through the approval
-- trigger above; the rest of the project keeps its access.
CREATE OR REPLACE FUNCTION lodge_revoke_access_input_approval(p_project uuid,p_rule uuid,p_approval uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    UPDATE public.access_input_approvals SET revoked_at=coalesce(revoked_at,now())
        WHERE id=p_approval AND project_id=p_project AND rule_id=p_rule;
    RETURN FOUND;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.grant_rule_reads_inputs(jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.revoke_input_rule_grants(uuid, uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_principal_input_change() FROM PUBLIC;
