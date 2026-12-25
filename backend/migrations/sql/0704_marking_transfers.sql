-- A merge adds the exact existing decision to the keeper. It never withdraws
-- the original source, which can still be live in another branch view.
CREATE FUNCTION lodge_private.copy_marking_sources(p_project uuid,p_actor uuid,p_args jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE kind text:=p_args->>'kind'; physical uuid:=(p_args->>'source')::uuid;
    target uuid:=(p_args->>'target')::uuid; logical uuid; target_logical uuid;
    source record; identifier uuid; copied integer:=0; source_table text;
BEGIN
    source_table:=lodge_private.access_asset_table(kind);
    IF kind NOT IN ('entity','relationship') OR source_table IS NULL THEN
        RAISE EXCEPTION 'Unsupported marking transfer' USING ERRCODE='22023';
    END IF;
    logical:=lodge_private.logical_access_target(p_project,kind,physical);
    IF NOT EXISTS(SELECT 1 FROM lodge_private.steward_markings a WHERE a.project_id=p_project
        AND a.target_kind=kind AND a.target_id=logical AND lodge_private.marking_source_survives(a.id)) THEN
        RETURN jsonb_build_object('copied',0);
    END IF;
    IF p_actor IS NULL THEN RAISE EXCEPTION 'A verified merge initiator is required' USING ERRCODE='42501'; END IF;
    PERFORM lodge_private.marking_project_fence(p_project);
    EXECUTE format('SELECT 1 FROM public.%I WHERE project_id=$1 AND id IN ($2,$3) ORDER BY id FOR UPDATE NOWAIT',source_table)
        USING p_project,physical,target;
    -- These fixed receivers check live identity, tenant and every selected
    -- root/property requirement. A proof conveys no ability to declassify.
    PERFORM public.lodge_admitted_tuple_evidence(p_project,kind,physical,'write',NULL);
    PERFORM public.lodge_admitted_tuple_evidence(p_project,kind,target,'write',NULL);
    logical:=lodge_private.logical_access_target(p_project,kind,physical);
    target_logical:=lodge_private.logical_access_target(p_project,kind,target);
    IF logical=target_logical THEN RETURN jsonb_build_object('copied',0); END IF;
    FOR source IN SELECT a.*,p.origin,p.marking_id,p.root_source_id,p.original_property_name,to_jsonb(p) AS provenance
        FROM lodge_private.steward_markings a JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
        WHERE a.project_id=p_project AND a.target_kind=kind AND a.target_id=logical
            AND lodge_private.marking_source_survives(a.id) ORDER BY a.id
    LOOP
        IF source.origin IN ('inherited','derived','reconciled') AND NOT lodge_private.robot_marking_source_current(source.id) THEN
            RAISE EXCEPTION 'The marking transfer source requires review' USING ERRCODE='42501';
        END IF;
        IF EXISTS(SELECT 1 FROM lodge_private.marking_source_transfers WHERE source_id=source.id AND target_physical_id=target) THEN
            CONTINUE;
        END IF;
        identifier:=gen_random_uuid();
        INSERT INTO lodge_private.steward_markings(id,project_id,key_id,target_kind,target_id,property_name,
            operations,assigned_by,created_at)
        VALUES(identifier,p_project,source.key_id,kind,target_logical,source.property_name,
            source.operations,source.assigned_by,source.created_at);
        INSERT INTO lodge_private.marking_source_provenance(source_id,marking_id,origin,parent_source_id,
            root_source_id,verified_at,original_property_name,original_snapshot)
        VALUES(identifier,source.marking_id,source.origin,source.id,source.root_source_id,
            CASE WHEN source.origin IN ('inherited','derived','reconciled') THEN clock_timestamp() END,
            source.original_property_name,jsonb_build_object('assignment',to_jsonb(source),'transfer_source',source.id));
        INSERT INTO lodge_private.marking_source_transfers(source_id,copied_source_id,source_physical_id,
            target_physical_id,actor_id,original_snapshot)
        VALUES(source.id,identifier,physical,target,p_actor,jsonb_build_object('assignment',to_jsonb(source),
            'source_physical_id',physical,'target_physical_id',target,'initiating_actor',p_actor));
        PERFORM lodge_private.project_steward_marking(identifier,true);
        -- Initial human copy captures its own seals. Later projection remains
        -- source-owned and cannot recreate a separately removed human floor.
        UPDATE lodge_private.marking_source_provenance SET verified_at=clock_timestamp() WHERE source_id=identifier;
        PERFORM lodge_private.capture_marking_control(identifier);
        PERFORM lodge_private.stage_marking_propagation(identifier);
        copied:=copied+1;
    END LOOP;
    RETURN jsonb_build_object('copied',copied);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.copy_marking_sources(uuid,uuid,jsonb) FROM PUBLIC;
DO $receiver$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_operate_marking(text,text)'::regprocedure);
    changed:=replace(definition,'SELECT * INTO person FROM public.users WHERE id=actor AND is_active;',
        'IF action=''sources.copy'' AND actor IS NULL THEN
             IF receipt->>''transaction'' IS DISTINCT FROM pg_current_xact_id()::text
                 OR jsonb_typeof(args) IS DISTINCT FROM ''object'' THEN
                 RAISE EXCEPTION ''Invalid marking transfer identity'' USING ERRCODE=''42501'';
             END IF;
             RETURN lodge_private.copy_marking_sources(project,NULL,args);
         END IF;
         SELECT * INTO person FROM public.users WHERE id=actor AND is_active;');
    IF changed=definition THEN RAISE EXCEPTION 'Signed marking empty-transfer inventory changed'; END IF;
    EXECUTE changed;
    definition:=changed;
    changed:=replace(definition,'IF action=''lineage.actor'' THEN',
        'IF action=''sources.copy'' THEN
             PERFORM lodge_private.admit_marking_lineage_actor(actor,tenant,NULL);
             RETURN lodge_private.copy_marking_sources(project,actor,args);
         END IF;
         IF action=''lineage.actor'' THEN');
    IF changed=definition THEN RAISE EXCEPTION 'Signed marking transfer inventory changed'; END IF;
    EXECUTE changed;
END
$receiver$;
