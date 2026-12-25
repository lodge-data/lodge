CREATE TABLE access_aggregate_releases (
    id uuid PRIMARY KEY REFERENCES access_aggregate_jobs(id),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL,
    version integer NOT NULL,
    access_tuple_id uuid,
    result jsonb NOT NULL,
    published_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (rule_id,version) REFERENCES access_aggregate_rule_versions(rule_id,version),
    FOREIGN KEY (rule_id,project_id) REFERENCES access_aggregate_rules(id,project_id),
    FOREIGN KEY (access_tuple_id,project_id) REFERENCES access_tuples(id,project_id)
);
CREATE INDEX ix_access_aggregate_releases_rule ON access_aggregate_releases(project_id,rule_id,published_at DESC);

CREATE TABLE lodge_private.access_aggregate_disclosure_keys (
    policy_id uuid PRIMARY KEY REFERENCES public.access_aggregate_disclosure_policies(id) ON DELETE CASCADE,
    secret bytea NOT NULL CHECK (octet_length(secret)=32)
);
CREATE TABLE lodge_private.access_aggregate_disclosures (
    release_id uuid PRIMARY KEY REFERENCES public.access_aggregate_releases(id) ON DELETE CASCADE,
    policy_id uuid NOT NULL REFERENCES public.access_aggregate_disclosure_policies(id) ON DELETE CASCADE,
    cells jsonb NOT NULL,
    changes jsonb NOT NULL,
    authority_inputs jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_access_aggregate_disclosures_policy ON lodge_private.access_aggregate_disclosures(policy_id);
REVOKE ALL ON lodge_private.access_aggregate_disclosure_keys,lodge_private.access_aggregate_disclosures FROM PUBLIC;

-- These are the current facts consumed by the approval authority resolver.
-- Only the worker and the boolean result gate can read this private snapshot.
CREATE FUNCTION lodge_private.aggregate_authority_inputs(p_project uuid,p_actor uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
WITH groups AS (SELECT group_id FROM public.group_members WHERE user_id=p_actor),
roles AS (
    SELECT role_id FROM public.project_members WHERE project_id=p_project AND user_id=p_actor
    UNION SELECT role_id FROM public.project_group_members WHERE project_id=p_project AND group_id IN (SELECT group_id FROM groups)
    UNION SELECT role_id FROM public.tenant_role_grants WHERE tenant_id IS NOT DISTINCT FROM (SELECT tenant_id FROM public.projects WHERE id=p_project)
       AND (user_id=p_actor OR group_id IN (SELECT group_id FROM groups))
)
SELECT jsonb_build_object(
    'user',(SELECT jsonb_build_object('id',id,'is_active',is_active,'is_admin',is_admin,'tenant_id',tenant_id) FROM public.users u WHERE id=p_actor),
    'project',(SELECT jsonb_build_object('id',id,'owner_id',owner_id,'tenant_id',tenant_id) FROM public.projects p WHERE id=p_project),
    'groups',(SELECT coalesce(jsonb_agg(group_id ORDER BY group_id),'[]'::jsonb) FROM groups),
    'roles',(SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.id),'[]'::jsonb) FROM public.role_definitions r WHERE id IN (SELECT role_id FROM roles)),
    'project_members',(SELECT coalesce(jsonb_agg(to_jsonb(m) ORDER BY m.id),'[]'::jsonb) FROM public.project_members m WHERE project_id=p_project AND user_id=p_actor),
    'project_groups',(SELECT coalesce(jsonb_agg(to_jsonb(m) ORDER BY m.id),'[]'::jsonb) FROM public.project_group_members m WHERE project_id=p_project AND group_id IN (SELECT group_id FROM groups)),
    'tenant_roles',(SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY t.id),'[]'::jsonb) FROM public.tenant_role_grants t WHERE tenant_id IS NOT DISTINCT FROM (SELECT tenant_id FROM public.projects WHERE id=p_project) AND (user_id=p_actor OR group_id IN (SELECT group_id FROM groups))),
    'authorities',(SELECT coalesce(jsonb_agg(to_jsonb(a) ORDER BY a.id),'[]'::jsonb) FROM public.access_key_authorities a WHERE project_id=p_project AND
        ((holder_kind='user' AND holder_id=p_actor) OR (holder_kind='group' AND holder_id IN (SELECT group_id FROM groups)) OR (holder_kind='role' AND holder_id IN (SELECT role_id FROM roles)))),
    'rules',(SELECT coalesce(jsonb_agg(to_jsonb(r) ORDER BY r.id),'[]'::jsonb) FROM public.access_rules r WHERE project_id=p_project)
)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.aggregate_authority_inputs(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.aggregate_manifest_current(p_project uuid,p_manifest jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    item jsonb;
    root jsonb;
    files jsonb;
    transaction_row jsonb;
    field_requirements jsonb;
    table_name text;
    properties text[];
    identifier uuid;
    logical_id uuid;
    aggregate_requirements jsonb;
BEGIN
    FOR item IN SELECT value FROM jsonb_array_elements(p_manifest) LOOP
        table_name := CASE item->>'kind' WHEN 'datatable' THEN 'data_tables' WHEN 'entity' THEN 'entities'
            WHEN 'relationship' THEN 'entity_relationships' END;
        IF table_name IS NULL THEN RETURN false; END IF;
        identifier := (item->>'id')::uuid;
        SELECT coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
            WHERE project_id=p_project AND asset_kind=item->>'kind' AND asset_id=identifier),identifier)
            INTO logical_id;
        IF EXISTS(SELECT 1 FROM public.access_rules WHERE project_id=p_project AND enabled
            AND kind='classification' AND applied_version<>version
            AND (definition #> '{selector,asset_kinds}') ? (item->>'kind')
            AND (NOT definition ? 'operations' OR (definition->'operations') ? 'aggregate'))
            OR EXISTS(SELECT 1 FROM lodge_private.access_record_holds WHERE project_id=p_project
                AND target_kind=item->>'kind' AND target_id=logical_id AND 'aggregate'=ANY(operations)) THEN
            RETURN false;
        END IF;
        SELECT coalesce(jsonb_agg(tuple_id::text ORDER BY tuple_id::text),'[]'::jsonb)
            INTO aggregate_requirements FROM (
                SELECT DISTINCT tuple_id FROM lodge_private.operation_rule_contributions
                WHERE project_id=p_project AND target_kind=item->>'kind'
                AND target_id=logical_id AND operation='aggregate'
                AND (property_name='' OR property_name IN (
                    SELECT value FROM jsonb_array_elements_text(item->'operation_properties')))
            ) requirements;
        IF aggregate_requirements IS DISTINCT FROM item->'aggregate_requirements' THEN RETURN false; END IF;
        EXECUTE format('SELECT to_jsonb(t) FROM public.%I t WHERE t.id=$1 AND t.project_id=$2',table_name)
            INTO root USING identifier,p_project;
        IF root IS DISTINCT FROM item->'record' THEN RETURN false; END IF;
        SELECT array_agg(value) INTO properties FROM jsonb_array_elements_text(item->'properties');
        SELECT coalesce(jsonb_agg(requirement ORDER BY requirement::text),'[]'::jsonb) INTO field_requirements FROM (
            SELECT jsonb_build_object('field',column_name,'tuple',access_tuple_id) AS requirement
            FROM public.access_column_requirements WHERE item->>'kind'='datatable' AND project_id=p_project
                AND datatable_id=identifier AND column_name IN (SELECT lower(unnest(properties)))
            UNION ALL SELECT jsonb_build_object('field',property_name,'tuple',tuple_id)
            FROM lodge_private.access_field_sources WHERE project_id=p_project AND target_kind=item->>'kind'
                AND target_id=coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
                    WHERE project_id=p_project AND asset_kind=item->>'kind' AND asset_id=identifier),identifier)
                AND property_name=ANY(CASE WHEN item->>'kind'='datatable'
                    THEN ARRAY(SELECT lower(unnest(properties))) ELSE properties END)
        ) requirements;
        IF field_requirements IS DISTINCT FROM item->'field_requirements' THEN RETURN false; END IF;
        IF item->>'kind'='datatable' THEN
            SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY f.id),'[]'::jsonb) INTO files
                FROM public.data_table_files f WHERE f.datatable_id=identifier AND f.end_transaction_id IS NULL;
            SELECT to_jsonb(t) INTO transaction_row FROM public.data_table_transactions t
                WHERE t.id=(root->>'live_transaction_id')::uuid;
            IF files IS DISTINCT FROM item->'files' OR transaction_row IS DISTINCT FROM item->'transaction' THEN RETURN false; END IF;
        END IF;
    END LOOP;
    RETURN true;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.aggregate_manifest_current(uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_aggregate_release_current(p_release uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
SELECT EXISTS (
    SELECT 1 FROM public.access_aggregate_releases result
    JOIN public.access_aggregate_jobs job ON job.id=result.id AND job.status='succeeded'
    JOIN public.access_aggregate_rules rule ON rule.id=result.rule_id AND rule.current_version=result.version AND rule.enabled
    JOIN public.access_aggregate_rule_versions version ON version.rule_id=result.rule_id AND version.version=result.version
    JOIN lodge_private.access_aggregate_job_evidence evidence ON evidence.job_id=result.id
    JOIN lodge_private.access_aggregate_disclosures disclosure ON disclosure.release_id=result.id
    WHERE result.id=p_release AND version.approved_at IS NOT NULL AND version.revoked_at IS NULL
      AND lodge_private.history_caller_can_read(result.project_id,result.tenant_id,result.access_tuple_id)
      AND disclosure.authority_inputs=lodge_private.aggregate_authority_inputs(result.project_id,version.approved_by)
      AND lodge_private.aggregate_manifest_current(result.project_id,evidence.source_manifest)
)
$fn$;
REVOKE ALL ON FUNCTION lodge_aggregate_release_current(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.aggregate_history_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF TG_OP='DELETE' THEN
        IF TG_TABLE_NAME='access_aggregate_releases' THEN
            IF NOT EXISTS (SELECT 1 FROM public.projects WHERE id=OLD.project_id) THEN RETURN OLD; END IF;
        END IF;
        IF TG_TABLE_SCHEMA='lodge_private' THEN
            IF NOT EXISTS (SELECT 1 FROM public.access_aggregate_disclosure_policies WHERE id=OLD.policy_id) THEN RETURN OLD; END IF;
        END IF;
        IF TG_TABLE_NAME='access_aggregate_disclosures' THEN
            IF NOT EXISTS (SELECT 1 FROM public.access_aggregate_releases WHERE id=OLD.release_id) THEN RETURN OLD; END IF;
        END IF;
    END IF;
    RAISE EXCEPTION 'benchmark disclosure history is immutable' USING ERRCODE='23514';
END
$fn$;
CREATE TRIGGER lodge_aggregate_release_immutable BEFORE UPDATE OR DELETE ON access_aggregate_releases
FOR EACH ROW EXECUTE FUNCTION lodge_private.aggregate_history_immutable();
CREATE TRIGGER lodge_aggregate_disclosure_immutable BEFORE UPDATE OR DELETE ON lodge_private.access_aggregate_disclosures
FOR EACH ROW EXECUTE FUNCTION lodge_private.aggregate_history_immutable();
CREATE TRIGGER lodge_aggregate_key_immutable BEFORE UPDATE OR DELETE ON lodge_private.access_aggregate_disclosure_keys
FOR EACH ROW EXECUTE FUNCTION lodge_private.aggregate_history_immutable();
REVOKE ALL ON FUNCTION lodge_private.aggregate_history_immutable() FROM PUBLIC;
