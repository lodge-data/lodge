CREATE OR REPLACE FUNCTION lodge_private.grant_input_source_approval(p_project uuid,p_rule uuid,p_kind text,p_row jsonb)
RETURNS uuid LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT approval.id FROM public.access_input_approvals approval
    JOIN public.access_rules rule ON rule.id=approval.rule_id AND rule.version=approval.rule_version AND rule.enabled
    JOIN public.tabular_ontology_mappings mapping ON mapping.id=approval.mapping_id AND mapping.project_id=p_project
    JOIN public.asset_materializations materialization ON materialization.id=approval.materialization_id
    JOIN public.tabular_ontology_materialization_runs run ON run.mapping_id=mapping.id AND run.project_id=p_project
    WHERE approval.project_id=p_project AND approval.rule_id=p_rule AND approval.source_kind='mapping'
      AND approval.completed_at IS NOT NULL AND approval.revoked_at IS NULL
      AND mapping.project_branch_id IS NULL AND mapping.status='active'
      AND materialization.project_id=p_project AND materialization.project_branch_id IS NULL
      AND materialization.asset_kind='datatable' AND materialization.asset_id=mapping.datatable_id
      AND materialization.metadata_json->>'transaction_id'=run.source_transaction_id::text
      AND approval.source_snapshot=jsonb_build_object('mapping',to_jsonb(mapping),'materialization',to_jsonb(materialization))
      AND run.project_branch_id IS NULL AND run.status IN ('running','stalled')
      AND run.cancel_requested_at IS NULL AND (run.deadline_at IS NULL OR run.deadline_at>statement_timestamp())
      AND run.lease_expires_at>statement_timestamp() AND run.lease_token IS NOT NULL
      AND public.lodge_access_admin_write_allowed(p_project,'source_inputs',
          approval.id::text||':'||run.id::text||':'||run.lease_token::text||':'||p_kind||':'||(p_row->>'id'))
    ORDER BY approval.created_at DESC,approval.id LIMIT 1
$fn$;
REVOKE ALL ON FUNCTION lodge_private.grant_input_source_approval(uuid,uuid,text,jsonb) FROM PUBLIC;
