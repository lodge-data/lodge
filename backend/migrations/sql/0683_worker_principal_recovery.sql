-- A queue recovery may start without ambient tenant or viewer. Return only
-- the recorded identity; content remains behind the caller's ordinary pool.
CREATE FUNCTION lodge_worker_principal(p_actor text, p_job uuid)
RETURNS TABLE(principal_kind text, principal_id text, tenant_id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    owner_id uuid;
    owning_tenant uuid;
BEGIN
    CASE p_actor
        WHEN 'continue_agent_goal' THEN
            SELECT g.user_id, g.tenant_id INTO owner_id, owning_tenant
            FROM public.conversation_agent_goals g WHERE g.id = p_job;
        WHEN 'execute_agent_task_node' THEN
            SELECT c.user_id, r.tenant_id INTO owner_id, owning_tenant
            FROM public.managed_pipeline_run_nodes n
            JOIN public.managed_pipeline_runs r ON r.id = n.run_id
            JOIN public.conversations c ON c.id = (n.counts->>'conversation_id')::uuid
                AND c.project_id = r.project_id AND c.tenant_id IS NOT DISTINCT FROM r.tenant_id
            WHERE n.id = p_job;
        WHEN 'run_geo_space_time_search' THEN
            SELECT s.created_by, s.tenant_id INTO owner_id, owning_tenant
            FROM public.geo_space_time_search_runs s WHERE s.id = p_job;
        WHEN 'validate_site_model' THEN
            SELECT s.created_by, s.tenant_id INTO owner_id, owning_tenant
            FROM public.site_models s WHERE s.id = p_job;
        WHEN 'run_ontology_operation_execution' THEN
            SELECT coalesce(r.executed_by, r.proposed_by), r.tenant_id INTO owner_id, owning_tenant
            FROM public.ontology_operation_executions e
            JOIN public.ontology_operation_runs r ON r.id = e.operation_run_id
            WHERE e.id = p_job;
        WHEN 'submit_model_run' THEN
            SELECT r.requested_by, r.tenant_id INTO owner_id, owning_tenant
            FROM public.model_runs r WHERE r.id = p_job;
        ELSE
            RAISE EXCEPTION 'unreviewed principal recovery actor' USING ERRCODE = '22023';
    END CASE;
    IF owner_id IS NOT NULL AND EXISTS (
        SELECT 1 FROM public.users u WHERE u.id = owner_id AND u.is_active
    ) THEN
        RETURN QUERY SELECT 'user'::text, owner_id::text, owning_tenant;
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_worker_principal(text, uuid) FROM PUBLIC;
