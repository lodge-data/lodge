-- Capture opaque requirement IDs under the same current viewer checks used
-- for disclosure. Private rule definitions and contribution rows stay private.
CREATE FUNCTION lodge_private.transfer_principal_current(p_project uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE kind text:=current_setting('lodge.principal_kind',true);
    principal text:=current_setting('lodge.principal_id',true); allowed boolean;
BEGIN
    IF kind='user' THEN
        RETURN EXISTS(SELECT 1 FROM public.users u JOIN public.projects p ON p.id=p_project
            WHERE u.id::text=principal AND u.is_active AND (u.tenant_id IS NOT DISTINCT FROM p.tenant_id OR u.is_admin));
    ELSIF kind='service_account' THEN
        RETURN EXISTS(SELECT 1 FROM public.service_accounts a JOIN public.projects p ON p.id=p_project
            WHERE a.id::text=principal AND a.deactivated_at IS NULL AND a.tenant_id IS NOT DISTINCT FROM p.tenant_id);
    ELSIF kind='guest' AND to_regclass('public.guests') IS NOT NULL THEN
        EXECUTE 'SELECT EXISTS(SELECT 1 FROM public.guests g JOIN public.projects p ON p.id=$1 '
            'WHERE g.id::text=$2 AND g.status=''active'' AND g.tenant_id IS NOT DISTINCT FROM p.tenant_id)'
            INTO allowed USING p_project,principal;
        RETURN coalesce(allowed,false);
    END IF;
    RETURN false;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.transfer_principal_current(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_admitted_tuple_evidence(p_project uuid,p_kind text,p_asset uuid,
    p_operation text,p_properties text[] DEFAULT NULL)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source record; requirement uuid; logical_id uuid;
    source_table text:=lodge_private.access_asset_table(p_kind);
BEGIN
    IF source_table IS NULL THEN RAISE EXCEPTION 'Unsupported asset kind' USING ERRCODE='23514'; END IF;
    EXECUTE format('SELECT r.project_id,coalesce(r.tenant_id,p.tenant_id) AS tenant_id,r.access_tuple_id AS requirement '
        'FROM public.%I r JOIN public.projects p ON p.id=r.project_id WHERE r.id=$1',source_table) INTO source USING p_asset;
    IF source.project_id IS DISTINCT FROM p_project OR NOT public.lodge_has_access_principal()
       OR NOT lodge_private.transfer_principal_current(p_project)
       OR (source.tenant_id IS NOT NULL AND source.tenant_id IS DISTINCT FROM
            nullif(current_setting('lodge.tenant_id',true),'')::uuid)
       OR EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(p_project,p_kind,ARRAY[p_asset],'read'))
       OR EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(p_project,p_kind,ARRAY[p_asset],p_operation)
            WHERE property_name='' OR p_properties IS NULL OR property_name=ANY(p_properties)) THEN
        RAISE EXCEPTION 'The selected content is not available for this operation' USING ERRCODE='42501';
    END IF;
    logical_id:=coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id=p_project AND asset_kind=p_kind AND asset_id=p_asset),p_asset);
    FOR requirement IN
        SELECT source.requirement WHERE source.requirement IS NOT NULL
        UNION SELECT c.tuple_id FROM lodge_private.property_rule_contributions c
            WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=logical_id
              AND (p_properties IS NULL OR c.property_name=ANY(p_properties))
        UNION SELECT c.tuple_id FROM lodge_private.operation_rule_contributions c
            WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=logical_id
              AND c.operation=p_operation AND (c.property_name='' OR p_properties IS NULL OR c.property_name=ANY(p_properties))
    LOOP
        IF NOT EXISTS(SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project
            AND v.tuple_id=requirement AND v.principal_kind=current_setting('lodge.principal_kind',true)
            AND v.principal_id=current_setting('lodge.principal_id',true)) THEN
            RAISE EXCEPTION 'The selected content is not available for this operation' USING ERRCODE='42501';
        END IF;
        RETURN NEXT requirement;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_admitted_tuple_evidence(uuid,text,uuid,text,text[]) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_admitted_tuple_evidence(uuid,text,uuid,text,text[]) TO lodge_app;
    END IF;
END
$grants$;

-- Original document bytes can contain every chunk and element, including rows
-- hidden from an ordinary SELECT. Inspect only their access metadata and refuse
-- the entire payload unless the current viewer can read every child.
CREATE FUNCTION lodge_admitted_document_payload_evidence(p_project uuid,p_document uuid,p_operation text)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE requirements uuid[]; child record;
    caller_tenant uuid:=nullif(current_setting('lodge.tenant_id',true),'')::uuid;
BEGIN
    SELECT coalesce(array_agg(id),ARRAY[]::uuid[]) INTO requirements
        FROM public.lodge_admitted_tuple_evidence(p_project,'document',p_document,p_operation,NULL) id;
    FOR child IN
        SELECT tenant_id,access_tuple_id FROM public.document_chunks WHERE document_id=p_document
        UNION SELECT tenant_id,access_tuple_id FROM public.document_elements WHERE document_id=p_document
    LOOP
        IF (caller_tenant IS NOT NULL AND child.tenant_id IS DISTINCT FROM caller_tenant)
            OR (child.access_tuple_id IS NOT NULL AND NOT EXISTS(
                SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project
                    AND v.tuple_id=child.access_tuple_id
                    AND v.principal_kind=current_setting('lodge.principal_kind',true)
                    AND v.principal_id=current_setting('lodge.principal_id',true))) THEN
            RAISE EXCEPTION 'The selected content is not available for this operation' USING ERRCODE='42501';
        END IF;
        requirements:=array_append(requirements,child.access_tuple_id);
    END LOOP;
    RETURN QUERY SELECT DISTINCT id FROM unnest(requirements) id WHERE id IS NOT NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_admitted_document_payload_evidence(uuid,uuid,text) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_admitted_document_payload_evidence(uuid,uuid,text) TO lodge_app;
    END IF;
END
$grants$;

CREATE FUNCTION lodge_private.copy_read_floor(p_project uuid,p_kind text,p_source uuid,p_target uuid)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source record; logical_id uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    SELECT * INTO source FROM lodge_private.history_source_state(p_kind,p_source);
    IF NOT FOUND OR source.project_id IS DISTINCT FROM p_project OR NOT EXISTS(
        SELECT 1 FROM lodge_private.history_source_state(p_kind,p_target) WHERE project_id=p_project) THEN
        RAISE EXCEPTION 'copy source or target is unavailable' USING ERRCODE='42501';
    END IF;
    logical_id:=lodge_private.logical_access_target(p_project,p_kind,p_target);
    IF source.requirement IS NULL THEN RETURN; END IF;
    INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,source_kind,source_id,tuple_id)
    VALUES(source.tenant_id,p_project,p_kind,logical_id,'direct',p_target,source.requirement)
    ON CONFLICT(project_id,target_kind,target_id,property_name,source_kind,source_id) DO UPDATE SET
        tuple_id=public.lodge_combine_access_tuples(p_project,ARRAY[access_requirement_contributions.tuple_id,EXCLUDED.tuple_id]);
    PERFORM public.lodge_recompute_access_requirement(p_project,p_kind,logical_id);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.copy_read_floor(uuid,text,uuid,uuid) FROM PUBLIC;
