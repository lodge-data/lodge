CREATE OR REPLACE FUNCTION lodge_private.marking_operator_key(p_project uuid,p_key uuid,p_actor uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',k.id,'project_id',p.id,'project_name',p.name,
        'dimension_id',k.dimension_id,'dimension_name',d.name,'value',k.value,'name',k.name,'sealed',k.sealed,
        'category',k.category,'description',k.description,'version',k.definition_version,'propagates',k.propagates,
        'default_operations',k.default_operations,'caller',jsonb_build_object(
            'may_grant',lodge_private.key_action_authorized(p.id,k.id,p_actor,'grant'),
            'may_assign',lodge_private.key_action_authorized(p.id,k.id,p_actor,'assign'),
            'may_remove',lodge_private.key_action_authorized(p.id,k.id,p_actor,'remove')))
    FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
        JOIN public.projects p ON p.id=k.project_id
    WHERE k.id=p_key AND p.id=p_project AND d.kind='marking' AND d.key<>'lodge_system'
$fn$;
CREATE OR REPLACE FUNCTION lodge_private.marking_assignment_metadata(p_id uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',a.id,'key_id',a.key_id,'project_id',a.project_id,
        'target_kind',a.target_kind,'target_id',a.target_id,'property_name',nullif(a.property_name,''),
        'operations',CASE WHEN p.origin IN ('inherited','derived','reconciled')
            AND NOT lodge_private.robot_marking_source_current(a.id,false) THEN '{}'::text[]
            ELSE lodge_private.marking_effective_operations(a.id) END,'original_operations',a.operations,
        'source_owned',EXISTS(SELECT 1 FROM lodge_private.marking_source_transfers t WHERE t.copied_source_id=a.id),
        'sealed',k.sealed,'assigned_by',a.assigned_by,'created_at',a.created_at,
        'origin',coalesce(p.origin,'manual'))
    FROM lodge_private.steward_markings a JOIN public.access_keys k ON k.id=a.key_id
    LEFT JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id WHERE a.id=p_id
$fn$;
DO $metadata$
DECLARE name text; definition text; changed text;
BEGIN
    FOREACH name IN ARRAY ARRAY['lodge_private.scoped_sealed_metadata(uuid,uuid,uuid)',
        'lodge_list_sealed_requirements(uuid,integer,uuid,uuid)'] LOOP
        definition:=pg_get_functiondef(name::regprocedure);
        changed:=replace(definition,'''property_name'',s.property_name,''operation'',s.operation,',
            '''property_name'',s.property_name,''operation'',s.operation,''control_only'',s.control_only,''assignment_id'',s.assignment_id,');
        IF changed=definition THEN RAISE EXCEPTION 'Sealed metadata inventory changed: %',name; END IF;
        EXECUTE changed;
    END LOOP;
END
$metadata$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
