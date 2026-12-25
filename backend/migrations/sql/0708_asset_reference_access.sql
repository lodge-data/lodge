REVOKE ALL ON public.lodge_visible_asset_references FROM PUBLIC;
DO $grants$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT SELECT ON public.lodge_visible_asset_references TO lodge_app;
END IF; END $grants$;

-- References carry no independent permission to see their target. A scalar
-- correlated probe also prevents the planner materializing every asset ID.
DO $policies$
DECLARE relation text; readable text; writable text; parent text; parent_column text; attachment record;
BEGIN
    FOREACH relation IN ARRAY ARRAY['asset_tags','project_asset_pins','asset_notes',
        'asset_comments','asset_custom_field_values'] LOOP
        readable:=format('(SELECT true FROM public.lodge_visible_asset_references a '
            'WHERE a.kind=%1$I.asset_kind AND a.id=%1$I.asset_id AND a.project_id=%1$I.project_id LIMIT 1) IS TRUE',relation);
        writable:=readable||format(' AND NOT EXISTS(SELECT 1 FROM public.lodge_denied_access_operations('
            '%1$I.project_id,%1$I.asset_kind,ARRAY[%1$I.asset_id],''write'') WHERE property_name='''')',relation);
        EXECUTE format('CREATE POLICY lodge_reference_read ON public.%I AS RESTRICTIVE FOR SELECT USING (%s)',relation,readable);
        EXECUTE format('CREATE POLICY lodge_reference_insert ON public.%I AS RESTRICTIVE FOR INSERT WITH CHECK (%s)',relation,writable);
        EXECUTE format('CREATE POLICY lodge_reference_update ON public.%I AS RESTRICTIVE FOR UPDATE USING (%s) WITH CHECK (%s)',relation,writable,writable);
        EXECUTE format('CREATE POLICY lodge_reference_delete ON public.%I AS RESTRICTIVE FOR DELETE USING (%s)',relation,writable);
    END LOOP;
    -- Bookmarks do not carry project_id. Their source's own tenant and record
    -- policies establish the target boundary; existing person ownership remains.
    readable:='(SELECT true FROM public.lodge_visible_asset_references a '
        'WHERE a.kind=user_asset_bookmarks.asset_kind AND a.id=user_asset_bookmarks.asset_id LIMIT 1) IS TRUE';
    EXECUTE format('CREATE POLICY lodge_reference_access ON public.user_asset_bookmarks AS RESTRICTIVE FOR ALL USING (%s) WITH CHECK (%s)',readable,readable);

    FOREACH relation IN ARRAY ARRAY['managed_pipeline_definition_versions','managed_pipeline_nodes',
        'managed_pipeline_triggers','managed_pipeline_runs','managed_pipeline_run_nodes',
        'managed_pipeline_backfills','managed_pipeline_writeback_effects','managed_pipeline_external_trigger_deliveries'] LOOP
        readable:=format('(SELECT true FROM public.managed_pipeline_definitions d '
            'WHERE d.id=%1$I.definition_id AND d.project_id=%1$I.project_id LIMIT 1) IS TRUE',relation);
        writable:=readable||format(' AND NOT EXISTS(SELECT 1 FROM public.lodge_denied_access_operations('
            '%1$I.project_id,''workflow_automation'',ARRAY[%1$I.definition_id],''write'') WHERE property_name='''')',relation);
        EXECUTE format('CREATE POLICY lodge_definition_read ON public.%I AS RESTRICTIVE FOR SELECT USING (%s)',relation,readable);
        EXECUTE format('CREATE POLICY lodge_definition_insert ON public.%I AS RESTRICTIVE FOR INSERT WITH CHECK (%s)',relation,writable);
        EXECUTE format('CREATE POLICY lodge_definition_update ON public.%I AS RESTRICTIVE FOR UPDATE USING (%s) WITH CHECK (%s)',relation,writable,writable);
        EXECUTE format('CREATE POLICY lodge_definition_delete ON public.%I AS RESTRICTIVE FOR DELETE USING (%s)',relation,writable);
    END LOOP;
    FOR attachment IN SELECT * FROM (VALUES
        ('managed_pipeline_run_events','managed_pipeline_runs','run_id'),
        ('managed_pipeline_external_trigger_credentials','managed_pipeline_triggers','trigger_id')
    ) AS attached(relation,parent,parent_column) LOOP
        relation:=attachment.relation; parent:=attachment.parent; parent_column:=attachment.parent_column;
        readable:=format('(SELECT true FROM public.%1$I p WHERE p.id=%2$I.%3$I '
            'AND p.project_id=%2$I.project_id LIMIT 1) IS TRUE',parent,relation,parent_column);
        writable:=format('(SELECT true FROM public.%1$I p WHERE p.id=%2$I.%3$I '
            'AND p.project_id=%2$I.project_id AND NOT EXISTS(SELECT 1 FROM public.lodge_denied_access_operations('
            'p.project_id,''workflow_automation'',ARRAY[p.definition_id],''write'') '
            'WHERE property_name='''') LIMIT 1) IS TRUE',parent,relation,parent_column);
        EXECUTE format('CREATE POLICY lodge_definition_read ON public.%I AS RESTRICTIVE FOR SELECT USING (%s)',relation,readable);
        EXECUTE format('CREATE POLICY lodge_definition_insert ON public.%I AS RESTRICTIVE FOR INSERT WITH CHECK (%s)',relation,writable);
        EXECUTE format('CREATE POLICY lodge_definition_update ON public.%I AS RESTRICTIVE FOR UPDATE USING (%s) WITH CHECK (%s)',relation,writable,writable);
        EXECUTE format('CREATE POLICY lodge_definition_delete ON public.%I AS RESTRICTIVE FOR DELETE USING (%s)',relation,writable);
    END LOOP;
END
$policies$;

-- Notification payloads may contain any previous field value. Inspect complete
-- opaque requirements for the actual recipient, including on an owner worker
-- connection; never materialize source content to make this decision.
CREATE FUNCTION lodge_notification_asset_visible(p_project uuid,p_kind text,p_id uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF p_kind='model_studio' THEN
        RETURN p_id=p_project AND EXISTS(SELECT 1 FROM public.projects WHERE id=p_project)
            AND current_setting('lodge.principal_kind',true)='user'
            AND EXISTS(SELECT 1 FROM public.users u JOIN public.projects p ON p.id=p_project
                WHERE u.id::text=current_setting('lodge.principal_id',true) AND u.is_active
                    AND (u.tenant_id IS NOT DISTINCT FROM p.tenant_id OR u.is_admin)
                    AND (p.tenant_id IS NULL OR p.tenant_id IS NOT DISTINCT FROM
                        nullif(current_setting('lodge.tenant_id',true),'')::uuid));
    END IF;
    IF p_kind='document' THEN
        PERFORM public.lodge_admitted_document_payload_evidence(p_project,p_id,'read');
    ELSE
        PERFORM public.lodge_admitted_tuple_evidence(p_project,p_kind,p_id,'read',NULL);
    END IF;
    RETURN true;
EXCEPTION WHEN insufficient_privilege THEN
    RETURN false;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_notification_asset_visible(uuid,text,uuid) FROM PUBLIC;
DO $grants$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_notification_asset_visible(uuid,text,uuid) TO lodge_app;
END IF; END $grants$;
