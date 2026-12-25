CREATE OR REPLACE FUNCTION lodge_private.sealed_requirement_digest(p_floor uuid) RETURNS text
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.hmac(convert_to(jsonb_build_array(s.id,s.project_id,s.target_kind,s.target_id,
        s.operation,s.property_name,s.key_id,s.version,k.name,k.value,d.name,s.control_only,s.assignment_id,
        CASE WHEN s.control_only THEN to_jsonb(a) END,
        CASE WHEN s.control_only THEN to_jsonb(provenance) END)::text,'UTF8'),s.nonce,'sha256'),'hex')
    FROM lodge_private.sealed_requirements s JOIN public.access_keys k ON k.id=s.key_id
    JOIN public.access_dimensions d ON d.id=k.dimension_id
    LEFT JOIN lodge_private.steward_markings a ON a.id=s.assignment_id
    LEFT JOIN lodge_private.marking_source_provenance provenance ON provenance.source_id=a.id WHERE s.id=p_floor
$fn$;

CREATE FUNCTION lodge_private.capture_marking_control(p_source uuid,p_force boolean DEFAULT false) RETURNS uuid
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE a lodge_private.steward_markings%ROWTYPE; required uuid; identifier uuid;
BEGIN
    SELECT * INTO STRICT a FROM lodge_private.steward_markings WHERE id=p_source;
    IF (cardinality(a.operations)<>0 AND NOT p_force) OR a.removed_at IS NOT NULL OR NOT EXISTS(
        SELECT 1 FROM public.access_keys WHERE id=a.key_id AND sealed) THEN RETURN NULL; END IF;
    IF NOT p_force AND EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p WHERE p.source_id=a.id
        AND p.origin IN ('inherited','derived','reconciled')) THEN RETURN NULL; END IF;
    required:=public.lodge_intern_access_tuple(a.project_id,'[]'::jsonb,ARRAY[a.key_id]);
    INSERT INTO lodge_private.sealed_requirements(project_id,target_kind,target_id,operation,
        property_name,key_id,tuple_id,control_only,assignment_id)
    VALUES(a.project_id,a.target_kind,a.target_id,'read',a.property_name,a.key_id,required,true,a.id)
    ON CONFLICT DO NOTHING RETURNING id INTO identifier;
    RETURN identifier;
END
$fn$;

-- Reuse the current authenticated approval and publication receiver. A control
-- has no content projection: publication withdraws only its exact assignment.
DO $controls$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.assign_steward_marking(uuid,uuid,uuid,jsonb)'::regprocedure);
    changed:=replace(definition,'AND target_kind=kind AND target_id=logical AND property_name=property AND removed_at IS NULL FOR UPDATE;',
        'AND target_kind=kind AND target_id=logical AND property_name=property AND removed_at IS NULL
         AND NOT EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p WHERE p.source_id=steward_markings.id
             AND p.origin IN (''inherited'',''derived'',''reconciled'',''column''))
         AND NOT EXISTS(SELECT 1 FROM lodge_private.marking_source_transfers t
             WHERE t.copied_source_id=steward_markings.id) FOR UPDATE;');
    IF changed=definition THEN RAISE EXCEPTION 'Marking assignment source inventory changed'; END IF;
    EXECUTE changed;
    definition:=pg_get_functiondef('lodge_private.remove_steward_marking(uuid,uuid,uuid,jsonb)'::regprocedure);
    changed:=replace(definition,'UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp(),removed_by=p_actor WHERE id=a.id;',
        'IF EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p WHERE p.source_id=a.id
                   AND p.origin IN (''inherited'',''derived'',''reconciled'')) THEN
             PERFORM lodge_private.capture_marking_control(a.id,true);
         END IF;
         SELECT coalesce(jsonb_agg(id ORDER BY id),''[]''::jsonb) INTO floors
         FROM lodge_private.sealed_requirements WHERE control_only AND assignment_id=a.id AND removed_at IS NULL;
         IF jsonb_array_length(floors)>0 THEN
             RETURN jsonb_build_object(''removed'',false,''sealed_floor_ids'',floors);
         END IF;
         UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp(),removed_by=p_actor WHERE id=a.id;
         DELETE FROM lodge_private.access_record_holds WHERE project_id=a.project_id AND target_kind=a.target_kind
             AND target_id=a.target_id AND source_kind=''maintenance'' AND rule_id=a.id
             AND instance_id=''00000000-0000-0000-0000-000000000000''::uuid;');
    IF changed=definition THEN RAISE EXCEPTION 'Marking removal inventory changed'; END IF;
    EXECUTE changed;
    definition:=pg_get_functiondef('lodge_private.publish_sealed_removal(uuid,integer)'::regprocedure);
    changed:=replace(definition,'IF saved.operation<>''read'' THEN',
        'IF saved.control_only THEN
             UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp(),removed_by=job.requested_by
             WHERE id=saved.assignment_id AND project_id=saved.project_id AND key_id=saved.key_id
                 AND target_kind=saved.target_kind AND target_id=saved.target_id
                 AND property_name=saved.property_name AND removed_at IS NULL;
             IF NOT FOUND THEN RAISE EXCEPTION ''Sealed assignment changed'' USING ERRCODE=''42501''; END IF;
             PERFORM lodge_private.project_steward_marking(saved.assignment_id,false);
             DELETE FROM lodge_private.access_record_holds WHERE project_id=saved.project_id AND target_kind=saved.target_kind
                 AND target_id=saved.target_id AND source_kind=''maintenance'' AND rule_id=saved.assignment_id
                 AND instance_id=''00000000-0000-0000-0000-000000000000''::uuid;
         ELSIF saved.operation<>''read'' THEN');
    IF changed=definition THEN RAISE EXCEPTION 'Sealed publication inventory changed'; END IF;
    EXECUTE changed;
END
$controls$;
REVOKE ALL ON FUNCTION lodge_private.capture_marking_control(uuid,boolean) FROM PUBLIC;
