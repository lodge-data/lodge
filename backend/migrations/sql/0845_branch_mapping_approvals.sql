-- An admin may approve a branch mapping as a rule input source, scoped to that
-- branch. The approval still pins the exact mapping row: it admits only a live,
-- leased run of that mapping on the same branch, reading a revision of Main or
-- of that branch, while the branch is active. A merge relabels the mapping onto
-- Main, so the row no longer matches its snapshot and Main needs a new approval.
CREATE OR REPLACE FUNCTION lodge_private.mapping_branch_open(p_project uuid,p_branch uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT p_branch IS NULL OR EXISTS(SELECT 1 FROM public.project_branches branch
        WHERE branch.id=p_branch AND branch.project_id=p_project
          AND branch.status='active' AND branch.archived_at IS NULL)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.mapping_branch_open(uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.grant_input_source_approval(p_project uuid,p_rule uuid,p_kind text,p_row jsonb)
RETURNS uuid LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT approval.id FROM public.access_input_approvals approval
    JOIN public.access_rules rule ON rule.id=approval.rule_id AND rule.version=approval.rule_version AND rule.enabled
    JOIN public.tabular_ontology_mappings mapping ON mapping.id=approval.mapping_id AND mapping.project_id=p_project
    JOIN public.tabular_ontology_materialization_runs run ON run.mapping_id=mapping.id AND run.project_id=p_project
    JOIN public.asset_materializations materialization ON materialization.project_id=p_project
      AND (materialization.project_branch_id IS NULL
           OR materialization.project_branch_id=mapping.project_branch_id)
      AND materialization.asset_kind='datatable' AND materialization.asset_id=mapping.datatable_id
      AND materialization.metadata_json->>'transaction_id'=run.source_transaction_id::text
    WHERE approval.project_id=p_project AND approval.rule_id=p_rule AND approval.source_kind='mapping'
      AND approval.completed_at IS NOT NULL AND approval.revoked_at IS NULL
      AND mapping.status='active'
      AND lodge_private.mapping_branch_open(p_project,mapping.project_branch_id)
      AND approval.source_snapshot->'mapping'=to_jsonb(mapping)
      AND run.project_branch_id IS NOT DISTINCT FROM mapping.project_branch_id
      -- A branch approval admits writes to that branch's rows only. A row
      -- without a label is a deletion of a row the trigger can no longer read.
      AND (mapping.project_branch_id IS NULL OR NOT p_row ? 'project_branch_id'
           OR p_row->>'project_branch_id'=mapping.project_branch_id::text)
      AND run.status IN ('running','stalled')
      AND run.cancel_requested_at IS NULL AND (run.deadline_at IS NULL OR run.deadline_at>statement_timestamp())
      AND run.lease_expires_at>statement_timestamp() AND run.lease_token IS NOT NULL
      AND public.lodge_access_admin_write_allowed(p_project,'source_inputs',
          approval.id::text||':'||run.id::text||':'||run.lease_token::text||':'||p_kind||':'||(p_row->>'id'))
    ORDER BY approval.created_at DESC,approval.id LIMIT 1
$fn$;
REVOKE ALL ON FUNCTION lodge_private.grant_input_source_approval(uuid,uuid,text,jsonb) FROM PUBLIC;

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
