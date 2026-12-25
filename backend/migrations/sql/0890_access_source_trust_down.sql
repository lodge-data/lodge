DROP FUNCTION public.lodge_access_held_items(uuid,text,uuid[]);
DROP FUNCTION public.lodge_access_hidden_records(uuid);
DROP FUNCTION public.lodge_access_waiting_sources(uuid);
DROP TABLE lodge_private.access_hold_sources;

-- Restore 0845's request, which locked the rule row.
CREATE OR REPLACE FUNCTION lodge_request_access_input_approval(p_project uuid,p_rule uuid,p_version integer,
    p_kind text,p_mapping uuid DEFAULT NULL,p_materialization uuid DEFAULT NULL) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE; approval uuid:=gen_random_uuid(); actor uuid;
    snapshot jsonb:='{}'::jsonb; mapping public.tabular_ontology_mappings%ROWTYPE; materialization public.asset_materializations%ROWTYPE;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    SELECT * INTO rule FROM public.access_rules WHERE id=p_rule AND project_id=p_project AND enabled AND version=p_version FOR UPDATE;
    IF rule.id IS NULL OR p_kind NOT IN ('existing','mapping') THEN
        RAISE EXCEPTION 'Input approval request is stale or invalid' USING ERRCODE='23514';
    END IF;
    IF p_kind='mapping' THEN
        SELECT * INTO mapping FROM public.tabular_ontology_mappings WHERE id=p_mapping AND project_id=p_project
            AND status='active' FOR SHARE;
        -- A merge or archive of the branch waits for this approval, then ends it.
        PERFORM 1 FROM public.project_branches WHERE id=mapping.project_branch_id FOR SHARE;
        SELECT * INTO materialization FROM public.asset_materializations WHERE id=p_materialization
            AND project_id=p_project AND asset_kind='datatable' AND asset_id=mapping.datatable_id
            AND (project_branch_id IS NULL OR project_branch_id=mapping.project_branch_id) FOR SHARE;
        IF mapping.id IS NULL OR materialization.id IS NULL
            OR NOT lodge_private.mapping_branch_open(p_project,mapping.project_branch_id) THEN
            RAISE EXCEPTION 'Choose an active mapping and its exact input revision' USING ERRCODE='23514';
        END IF;
        snapshot:=jsonb_build_object('mapping',to_jsonb(mapping),'materialization',to_jsonb(materialization));
    ELSIF p_mapping IS NOT NULL OR p_materialization IS NOT NULL THEN
        RAISE EXCEPTION 'Existing input approval cannot name a mapping' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.access_input_approvals(id,tenant_id,project_id,rule_id,rule_version,actor_id,source_kind,
        mapping_id,materialization_id,source_snapshot)
    VALUES(approval,rule.tenant_id,p_project,p_rule,p_version,actor,p_kind,p_mapping,p_materialization,snapshot);
    INSERT INTO public.access_work(tenant_id,project_id,kind,payload,requested_by)
    VALUES(rule.tenant_id,p_project,'input_approve',jsonb_build_object('approval_id',approval),actor);
    RETURN approval;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_request_access_input_approval(uuid,uuid,integer,text,uuid,uuid) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_request_access_input_approval(uuid,uuid,integer,text,uuid,uuid) TO lodge_app;
    END IF;
END
$grants$;
