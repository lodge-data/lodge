-- Running a pipeline uses it; it does not change it. 0708 put every pipeline
-- child table behind the definition's 'write' operation, so an item editor
-- restriction also stopped people who may only run the pipeline (an app's
-- signed-in reviewers, uploads that start a run) from recording that run.
-- Execution records now need only the definition to be visible. The
-- definition's structure (versions, nodes, trigger settings and credentials)
-- keeps requiring 'write'. Who may start a run stays with pipeline.run and the
-- pipeline routes; this layer only decides whose edits a restriction refuses.
DO $policies$
DECLARE relation text; readable text;
BEGIN
    FOREACH relation IN ARRAY ARRAY['managed_pipeline_runs','managed_pipeline_run_nodes',
        'managed_pipeline_backfills','managed_pipeline_writeback_effects',
        'managed_pipeline_external_trigger_deliveries'] LOOP
        readable:=format('(SELECT true FROM public.managed_pipeline_definitions d '
            'WHERE d.id=%1$I.definition_id AND d.project_id=%1$I.project_id LIMIT 1) IS TRUE',relation);
        EXECUTE format('DROP POLICY lodge_definition_insert ON public.%I',relation);
        EXECUTE format('DROP POLICY lodge_definition_update ON public.%I',relation);
        EXECUTE format('DROP POLICY lodge_definition_delete ON public.%I',relation);
        EXECUTE format('CREATE POLICY lodge_definition_insert ON public.%I AS RESTRICTIVE FOR INSERT WITH CHECK (%s)',relation,readable);
        EXECUTE format('CREATE POLICY lodge_definition_update ON public.%I AS RESTRICTIVE FOR UPDATE USING (%s) WITH CHECK (%s)',relation,readable,readable);
        EXECUTE format('CREATE POLICY lodge_definition_delete ON public.%I AS RESTRICTIVE FOR DELETE USING (%s)',relation,readable);
    END LOOP;
    readable:='(SELECT true FROM public.managed_pipeline_runs p WHERE p.id=managed_pipeline_run_events.run_id '
        'AND p.project_id=managed_pipeline_run_events.project_id LIMIT 1) IS TRUE';
    DROP POLICY lodge_definition_insert ON public.managed_pipeline_run_events;
    DROP POLICY lodge_definition_update ON public.managed_pipeline_run_events;
    DROP POLICY lodge_definition_delete ON public.managed_pipeline_run_events;
    EXECUTE format('CREATE POLICY lodge_definition_insert ON public.managed_pipeline_run_events AS RESTRICTIVE FOR INSERT WITH CHECK (%s)',readable);
    EXECUTE format('CREATE POLICY lodge_definition_update ON public.managed_pipeline_run_events AS RESTRICTIVE FOR UPDATE USING (%s) WITH CHECK (%s)',readable,readable);
    EXECUTE format('CREATE POLICY lodge_definition_delete ON public.managed_pipeline_run_events AS RESTRICTIVE FOR DELETE USING (%s)',readable);

    -- A run stamps when its trigger last fired and when it fires next. That
    -- bookkeeping is use; every other trigger column is the pipeline's design.
    -- The row policy admits visible updates and the guard below refuses a
    -- design change by anyone the item's editor restriction excludes.
    readable:='(SELECT true FROM public.managed_pipeline_definitions d '
        'WHERE d.id=managed_pipeline_triggers.definition_id AND d.project_id=managed_pipeline_triggers.project_id LIMIT 1) IS TRUE';
    DROP POLICY lodge_definition_update ON public.managed_pipeline_triggers;
    EXECUTE format('CREATE POLICY lodge_definition_update ON public.managed_pipeline_triggers AS RESTRICTIVE FOR UPDATE USING (%s) WITH CHECK (%s)',readable,readable);
END
$policies$;

-- Runs as the caller, so the denial describes the connection making the
-- change, never the function's owner.
CREATE FUNCTION lodge_private.pipeline_trigger_edit_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE bookkeeping text[]:=ARRAY['last_fire_at','next_fire_at','updated_at'];
BEGIN
    -- The platform's own connections (no access principal, such as the
    -- scheduler) are not subject to item editor restrictions. This mirrors
    -- lodge_has_access_principal(), which the runtime role cannot call.
    IF NOT (coalesce(current_setting('lodge.principal_kind',true)
          IN ('user','service_account','public_app','guest'),false)
        AND NULLIF(btrim(current_setting('lodge.principal_id',true)),'') IS NOT NULL) THEN
        RETURN NEW;
    END IF;
    IF (to_jsonb(NEW)-bookkeeping) IS NOT DISTINCT FROM (to_jsonb(OLD)-bookkeeping) THEN
        RETURN NEW;
    END IF;
    IF EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(OLD.project_id,'workflow_automation',
        ARRAY[OLD.definition_id],'write') WHERE property_name='') THEN
        RAISE EXCEPTION 'Only this pipeline''s editors can change its triggers' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.pipeline_trigger_edit_guard() FROM PUBLIC;
CREATE TRIGGER lodge_pipeline_trigger_edit_guard BEFORE UPDATE ON public.managed_pipeline_triggers
FOR EACH ROW EXECUTE FUNCTION lodge_private.pipeline_trigger_edit_guard();


-- A function's source is part of every pipeline that runs it. The caller may
-- not be able to see every such pipeline, so this looks at all of them and
-- answers only whether one excludes the caller from editing, never which. It
-- answers only for a function of a project in the caller's own tenant.
CREATE FUNCTION lodge_function_edit_blocked(p_project uuid,p_function uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT public.lodge_has_access_principal() OR NOT EXISTS(
        SELECT 1 FROM public.projects p JOIN public.functions f ON f.project_id=p.id
        WHERE p.id=p_project AND f.id=p_function AND (p.tenant_id IS NULL OR
            p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)) THEN
        RAISE EXCEPTION 'function is not available' USING ERRCODE='42501';
    END IF;
    -- One denial lookup covers every pipeline that runs the function.
    RETURN EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(p_project,'workflow_automation',
        ARRAY(SELECT DISTINCT d.id FROM public.managed_pipeline_definitions d
            JOIN public.managed_pipeline_nodes n ON n.definition_id=d.id
            WHERE d.project_id=p_project AND d.archived_at IS NULL
              AND n.config->>'function_id'=p_function::text),'write')
        WHERE property_name='');
END
$fn$;
REVOKE ALL ON FUNCTION lodge_function_edit_blocked(uuid,uuid) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_function_edit_blocked(uuid,uuid) TO lodge_app;
END IF; END $grant$;
