CREATE FUNCTION lodge_private.project_steward_marking(p_id uuid,p_active boolean)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE a lodge_private.steward_markings%ROWTYPE; requirement uuid;
BEGIN
    SELECT * INTO STRICT a FROM lodge_private.steward_markings WHERE id=p_id;
    IF p_active THEN
        requirement:=public.lodge_intern_access_tuple(a.project_id,'[]'::jsonb,ARRAY[a.key_id]);
    END IF;
    IF 'read'=ANY(a.operations) AND a.property_name='' THEN
        PERFORM public.lodge_set_access_contributions(a.project_id,'direct',a.id,jsonb_build_array(
            jsonb_build_object('target_kind',a.target_kind,'target_id',a.target_id,'tuple_id',requirement)));
    ELSIF 'read'=ANY(a.operations) THEN
        PERFORM lodge_private.set_access_field_contribution(a.project_id,'direct',a.id,
            a.target_kind,a.target_id,a.property_name,requirement);
    END IF;
    -- Independent operations remain explicit even when read is also restricted.
    -- This preserves the complete decision if a read source is later withdrawn.
    IF p_active THEN
        INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
            operation,property_name,source_kind,source_id,tuple_id)
        SELECT a.project_id,a.target_kind,a.target_id,operation,a.property_name,'steward',a.id,requirement
        FROM unnest(a.operations) operation WHERE operation<>'read'
        ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
        DO UPDATE SET tuple_id=EXCLUDED.tuple_id;
    ELSE
        DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=a.project_id
            AND target_kind=a.target_kind AND target_id=a.target_id AND source_kind='steward' AND source_id=a.id;
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.project_steward_marking(uuid,boolean) FROM PUBLIC;

CREATE FUNCTION lodge_private.assign_steward_marking(p_project uuid,p_key uuid,p_actor uuid,p_args jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE kind text:=p_args->>'target_kind'; physical uuid:=(p_args->>'target_id')::uuid;
    property text:=coalesce(p_args->>'property_name',''); source_table text;
    source_tenant uuid; source_own uuid; property_exists boolean; selected_rows integer; property_check text;
    logical uuid; chosen_ops text[]; saved lodge_private.steward_markings%ROWTYPE; identifier uuid;
BEGIN
    source_table:=lodge_private.access_asset_table(kind);
    IF source_table IS NULL OR kind='model_studio' OR (property<>'' AND kind NOT IN ('entity','relationship','datatable'))
       OR length(property)>1024 OR (p_args ? 'property_name' AND p_args->>'property_name' IS NOT NULL AND btrim(property)='') THEN
        RAISE EXCEPTION 'Unsupported marking target' USING ERRCODE='22023';
    END IF;
    -- Contention cannot leave a project fence waiting on another writer's row.
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    IF kind='datatable' THEN property:=lower(property); END IF;
    property_check:=CASE WHEN property='' THEN 'true'
        WHEN kind IN ('entity','relationship') THEN '(t.properties -> $3) IS NOT NULL'
        ELSE 'EXISTS(SELECT 1 FROM jsonb_array_elements(coalesce(t.columns::jsonb,''[]''::jsonb)) c WHERE lower(c->>''name'')=$3)' END;
    EXECUTE format('SELECT t.tenant_id,t.own_access_tuple_id,%s FROM public.%I t '
        'WHERE t.id=$1 AND t.project_id=$2 FOR UPDATE NOWAIT',property_check,source_table)
        INTO source_tenant,source_own,property_exists USING physical,p_project,property;
    GET DIAGNOSTICS selected_rows=ROW_COUNT;
    IF selected_rows<>1 OR (source_tenant IS NOT NULL AND source_tenant IS DISTINCT FROM
        (SELECT tenant_id FROM public.projects WHERE id=p_project)) THEN
        RAISE EXCEPTION 'Marking target is unavailable' USING ERRCODE='42501';
    END IF;
    IF NOT lodge_private.key_action_authorized(p_project,p_key,p_actor,'assign') THEN
        RAISE EXCEPTION 'Current assignment authority is required' USING ERRCODE='42501';
    END IF;
    IF property<>'' AND kind IN ('entity','relationship') AND NOT (
        property_exists OR EXISTS(
            SELECT 1 FROM public.entity_restricted_properties r WHERE r.project_id=p_project
                AND ((kind='entity' AND r.entity_id=physical) OR (kind='relationship' AND r.relationship_id=physical))
                AND r.property_name=property)) THEN
        RAISE EXCEPTION 'The selected property is unavailable' USING ERRCODE='22023';
    END IF;
    IF kind='datatable' AND property<>'' THEN
        IF NOT property_exists THEN
            RAISE EXCEPTION 'The selected column is unavailable' USING ERRCODE='22023';
        END IF;
    END IF;
    IF p_args->'operations' IS NULL OR p_args->'operations'='null'::jsonb THEN
        SELECT default_operations INTO chosen_ops FROM public.access_keys WHERE id=p_key;
    ELSE
        SELECT array_agg(DISTINCT value ORDER BY value) INTO chosen_ops FROM jsonb_array_elements_text(p_args->'operations');
    END IF;
    IF coalesce(cardinality(chosen_ops),0)=0 OR NOT chosen_ops <@ ARRAY['read','write','export','embed','agent','aggregate']::text[] THEN
        RAISE EXCEPTION 'Choose supported marking operations' USING ERRCODE='22023';
    END IF;
    logical:=lodge_private.logical_access_target(p_project,kind,physical);
    SELECT * INTO saved FROM lodge_private.steward_markings WHERE project_id=p_project AND key_id=p_key
        AND target_kind=kind AND target_id=logical AND property_name=property AND removed_at IS NULL FOR UPDATE;
    IF FOUND THEN
        -- Assignment adds restrictions. Narrowing requires a separate removal.
        chosen_ops:=ARRAY(SELECT DISTINCT unnest(saved.operations||chosen_ops) ORDER BY 1);
        UPDATE lodge_private.steward_markings SET operations=chosen_ops WHERE id=saved.id;
        identifier:=saved.id;
    ELSE
        INSERT INTO lodge_private.steward_markings(project_id,key_id,target_kind,target_id,property_name,operations,assigned_by)
        VALUES(p_project,p_key,kind,logical,property,chosen_ops,p_actor) RETURNING id INTO identifier;
    END IF;
    IF source_own IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.access_requirement_contributions
        WHERE project_id=p_project AND target_kind=kind AND target_id=logical AND property_name IS NULL) THEN
        PERFORM public.lodge_set_access_contributions(p_project,'direct',logical,jsonb_build_array(
            jsonb_build_object('target_kind',kind,'target_id',logical,'tuple_id',source_own)));
    END IF;
    PERFORM lodge_private.project_steward_marking(identifier,true);
    RETURN lodge_private.marking_assignment_metadata(identifier);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.assign_steward_marking(uuid,uuid,uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.remove_steward_marking(p_project uuid,p_key uuid,p_actor uuid,p_args jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE a lodge_private.steward_markings%ROWTYPE; source_table text; floors jsonb;
BEGIN
    SELECT * INTO a FROM lodge_private.steward_markings
    WHERE id=(p_args->>'assignment_id')::uuid AND project_id=p_project AND key_id=p_key;
    IF NOT FOUND THEN RAISE EXCEPTION 'Marking assignment is unavailable' USING ERRCODE='42501'; END IF;
    source_table:=lodge_private.access_asset_table(a.target_kind);
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    EXECUTE format('SELECT 1 FROM public.%I WHERE project_id=$1 AND (id=$2 OR id IN '
        '(SELECT asset_id FROM lodge_private.asset_access_instances WHERE project_id=$1 AND asset_kind=$3 '
        'AND logical_asset_id=$2)) ORDER BY id FOR UPDATE NOWAIT',source_table) USING p_project,a.target_id,a.target_kind;
    IF NOT lodge_private.key_action_authorized(p_project,p_key,p_actor,'remove') THEN
        RAISE EXCEPTION 'Current removal authority is required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO a FROM lodge_private.steward_markings WHERE id=a.id FOR UPDATE;
    IF a.removed_at IS NOT NULL THEN RETURN jsonb_build_object('removed',false,'sealed_floor_ids','[]'::jsonb); END IF;
    UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp(),removed_by=p_actor WHERE id=a.id;
    PERFORM lodge_private.project_steward_marking(a.id,false);
    SELECT coalesce(jsonb_agg(id ORDER BY id),'[]'::jsonb) INTO floors FROM lodge_private.sealed_requirements
    WHERE project_id=p_project AND key_id=p_key AND target_kind=a.target_kind AND target_id=a.target_id
        AND property_name=a.property_name AND operation=ANY(a.operations) AND removed_at IS NULL;
    RETURN jsonb_build_object('removed',true,'sealed_floor_ids',floors);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.remove_steward_marking(uuid,uuid,uuid,jsonb) FROM PUBLIC;
