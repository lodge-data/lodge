CREATE OR REPLACE FUNCTION lodge_private.history_source_state(p_kind text, p_id uuid)
RETURNS TABLE(project_id uuid, tenant_id uuid, requirement uuid, payload_requirement uuid, payload_resolved boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source_table text := lodge_private.access_asset_table(p_kind);
BEGIN
    IF p_kind IN ('model_studio','ontology_studio') OR (p_kind='ontology_workspace' AND EXISTS (SELECT 1 FROM public.projects WHERE id=p_id)) THEN
        RETURN QUERY SELECT p.id, p.tenant_id, NULL::uuid, NULL::uuid, TRUE FROM public.projects p
        WHERE p.id = p_id;
    ELSIF source_table IS NOT NULL THEN
        RETURN QUERY EXECUTE format(
            'SELECT r.project_id, COALESCE(r.tenant_id, p.tenant_id), r.access_tuple_id, '
            'lodge_private.history_payload_requirement(r.project_id, $2, r.id, r.access_tuple_id), '
            'lodge_private.history_graph_inputs_resolved($2, r.id) '
            'FROM public.%I r LEFT JOIN public.projects p ON p.id = r.project_id '
            'WHERE r.id = $1', source_table
        ) USING p_id, p_kind;
    END IF;
END
$fn$;

-- Captures and writers lock the same bundle rows. A source change already in
-- flight commits before capture; a later change sees and tightens that history.
CREATE OR REPLACE FUNCTION lodge_private.lock_history_source_rows(p_kind text, p_ids uuid[])
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE source_table text := CASE WHEN p_kind IN ('model_studio','ontology_studio') THEN 'projects'
    ELSE lodge_private.access_asset_table(p_kind) END;
BEGIN
    IF p_kind='ontology_workspace' THEN
        PERFORM 1 FROM public.projects WHERE id=ANY(p_ids) ORDER BY id FOR UPDATE;
    END IF;
    IF source_table IS NULL OR p_ids IS NULL OR cardinality(p_ids)=0 THEN RETURN; END IF;
    EXECUTE format('SELECT 1 FROM public.%I WHERE id=ANY($1) ORDER BY id FOR UPDATE', source_table)
        USING p_ids;
    IF p_kind='relationship' THEN
        PERFORM 1 FROM public.tabular_relationship_bundles b
        WHERE b.relationship_ids && p_ids
        ORDER BY b.branch_scope_id,b.bundle_id FOR UPDATE;
    END IF;
END
$fn$;


