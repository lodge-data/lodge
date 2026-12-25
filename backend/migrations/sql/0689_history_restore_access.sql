CREATE OR REPLACE FUNCTION lodge_private.history_caller_is_privileged()
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE')
    FROM pg_roles r JOIN pg_class c ON c.oid = 'public.asset_versions'::regclass
    WHERE r.rolname = COALESCE(NULLIF(current_setting('role', true), 'none'), session_user)
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.history_caller_can_read(
    p_project uuid, p_tenant uuid, p_tuple uuid
) RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT COALESCE(lodge_private.history_caller_is_privileged(), FALSE) OR (
        public.lodge_has_access_principal()
        AND (NULLIF(current_setting('lodge.tenant_id', true), '') IS NULL
            OR p_tenant IS NOT DISTINCT FROM NULLIF(current_setting('lodge.tenant_id', true), '')::uuid
            OR (p_tenant IS NULL AND EXISTS (
                SELECT 1 FROM public.projects WHERE id=p_project AND tenant_id IS NULL
            )))
        AND (p_tuple IS NULL OR EXISTS (
            SELECT 1 FROM public.principal_visible_tuples v
            WHERE v.tuple_id = p_tuple AND v.project_id = p_project
                AND v.principal_kind = current_setting('lodge.principal_kind', true)
                AND v.principal_id = current_setting('lodge.principal_id', true)
        ))
    )
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_inherit_history_access(
    p_kind text, p_asset uuid, p_version uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    saved record;
    target record;
    target_table text := lodge_private.access_asset_table(p_kind);
BEGIN
    SELECT asset_kind, asset_id, project_id, tenant_id, access_tuple_id,
        access_parent_resolved INTO saved FROM public.asset_versions WHERE id = p_version;
    IF NOT FOUND OR saved.asset_kind IS DISTINCT FROM p_kind OR target_table IS NULL THEN
        RAISE EXCEPTION 'history inheritance source is unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO target FROM lodge_private.history_source_state(p_kind, p_asset);
    IF NOT FOUND OR target.project_id IS DISTINCT FROM saved.project_id OR (
        p_asset <> saved.asset_id AND NOT EXISTS (
            SELECT 1 FROM lodge_private.asset_access_instances a
            JOIN lodge_private.asset_access_instances b ON b.project_id = a.project_id
                AND b.asset_kind = a.asset_kind AND b.logical_asset_id = a.logical_asset_id
            WHERE a.project_id = saved.project_id AND a.asset_kind = p_kind
                AND a.asset_id = saved.asset_id AND b.asset_id = p_asset
        )
    ) THEN
        RAISE EXCEPTION 'history inheritance source is unavailable' USING ERRCODE = '42501';
    END IF;
    IF saved.access_parent_resolved IS NOT TRUE
        OR NOT lodge_private.history_caller_can_read(saved.project_id, saved.tenant_id, saved.access_tuple_id)
        OR NOT lodge_private.history_caller_can_read(target.project_id, target.tenant_id, target.requirement) THEN
        RAISE EXCEPTION 'history inheritance source is unavailable' USING ERRCODE = '42501';
    END IF;
    IF saved.access_tuple_id IS NULL THEN
        RETURN;
    END IF;
    EXECUTE format(
        'UPDATE public.%I SET own_access_tuple_id = '
        'public.lodge_combine_access_tuples($1, ARRAY[own_access_tuple_id, $2]) '
        'WHERE id = $3 AND project_id = $1', target_table
    ) USING saved.project_id, saved.access_tuple_id, p_asset;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_promote_asset_history(
    p_kind text, p_source uuid, p_target uuid, p_branch uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    target record;
    saved record;
BEGIN
    SELECT * INTO source FROM lodge_private.history_source_state(p_kind, p_source);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'history merge target is unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO target FROM lodge_private.history_source_state(p_kind, p_target);
    IF NOT FOUND OR source.project_id IS DISTINCT FROM target.project_id
        OR NOT EXISTS (SELECT 1 FROM public.project_branches WHERE id=p_branch AND project_id=target.project_id)
        OR NOT lodge_private.history_caller_can_read(target.project_id, target.tenant_id, target.requirement)
        OR NOT lodge_private.history_caller_can_read(source.project_id, source.tenant_id, source.requirement)
        OR (p_source <> p_target AND NOT EXISTS (
            SELECT 1 FROM lodge_private.asset_access_instances a
            JOIN lodge_private.asset_access_instances b ON b.project_id=a.project_id
                AND b.asset_kind=a.asset_kind AND b.logical_asset_id=a.logical_asset_id
            WHERE a.project_id=target.project_id AND a.asset_kind=p_kind
                AND a.asset_id=p_source AND b.asset_id=p_target
        )) THEN
        RAISE EXCEPTION 'history merge target is unavailable' USING ERRCODE = '42501';
    END IF;
    PERFORM lodge_private.lock_history_source_rows(p_kind, ARRAY[p_target]);
    PERFORM pg_advisory_xact_lock(hashtextextended('asset_version:' || p_kind || ':' || p_target, 0));
    FOR saved IN SELECT id FROM public.asset_versions
        WHERE project_id=target.project_id AND asset_kind=p_kind
            AND asset_id=p_source AND project_branch_id=p_branch
        ORDER BY created_at, id FOR UPDATE
    LOOP
        UPDATE public.asset_versions SET asset_id=p_target, version_number=0, project_branch_id=NULL
        WHERE id=saved.id;
    END LOOP;
    IF p_kind='datatable' THEN
        UPDATE public.datatable_schema_snapshots SET datatable_id=p_target, project_branch_id=NULL
        WHERE project_id=target.project_id AND datatable_id IN (p_source, p_target)
            AND project_branch_id=p_branch;
    END IF;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_promote_operation_input_history(p_branch uuid, p_runs uuid[])
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    parent record;
    checked integer := 0;
    changed integer;
    total integer := 0;
BEGIN
    FOR parent IN SELECT r.id, r.project_id, COALESCE(r.tenant_id,p.tenant_id) AS tenant_id,
        r.access_tuple_id, r.project_branch_id FROM public.ontology_operation_runs r
        LEFT JOIN public.projects p ON p.id=r.project_id WHERE r.id=ANY(p_runs)
        ORDER BY r.id FOR UPDATE OF r
    LOOP
        IF parent.project_branch_id IS NOT NULL
            OR NOT EXISTS (SELECT 1 FROM public.project_branches WHERE id=p_branch AND project_id=parent.project_id)
            OR NOT lodge_private.history_caller_can_read(parent.project_id,parent.tenant_id,parent.access_tuple_id) THEN
            RAISE EXCEPTION 'history merge target is unavailable' USING ERRCODE='42501';
        END IF;
        checked := checked + 1;
        UPDATE public.ontology_operation_input_snapshots SET project_branch_id=NULL
        WHERE operation_run_id=parent.id AND project_id=parent.project_id AND project_branch_id=p_branch;
        GET DIAGNOSTICS changed = ROW_COUNT;
        total := total + changed;
    END LOOP;
    IF checked <> cardinality(ARRAY(SELECT DISTINCT unnest(p_runs))) THEN
        RAISE EXCEPTION 'history merge target is unavailable' USING ERRCODE='42501';
    END IF;
    RETURN total;
END
$fn$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;

