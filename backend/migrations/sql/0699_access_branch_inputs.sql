-- Overlay deletions can change related inputs without deleting a content row.
-- They require the same exact current authority as the corresponding row write.
CREATE FUNCTION lodge_private.guard_branch_access_input() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE before jsonb; after jsonb; input record; watched record; row_data jsonb; source_table text; new_fork boolean;
    fields text[]:=ARRAY['project_id','tenant_id','branch_id','resource_kind','resource_id','logical_resource_id','change_type'];
BEGIN
    IF TG_OP<>'INSERT' THEN SELECT jsonb_object_agg(key,value) INTO before FROM jsonb_each(to_jsonb(OLD)) WHERE key=ANY(fields); END IF;
    IF TG_OP<>'DELETE' THEN SELECT jsonb_object_agg(key,value) INTO after FROM jsonb_each(to_jsonb(NEW)) WHERE key=ANY(fields); END IF;
    IF before IS NOT DISTINCT FROM after THEN RETURN NULL; END IF;
    -- ORM tracking first records a new row, then copy-on-write attaches that
    -- still-unreviewed row to its Main identity in the same logical operation.
    new_fork:=coalesce(before->>'change_type'='created' AND after->>'change_type'='updated'
        AND before->>'logical_resource_id'=before->>'resource_id'
        AND (before-ARRAY['logical_resource_id','change_type'])=(after-ARRAY['logical_resource_id','change_type']),false);
    FOR input IN SELECT DISTINCT value FROM (VALUES(before),(after)) changes(value) WHERE value IS NOT NULL LOOP
        source_table:=lodge_private.access_asset_table(input.value->>'resource_kind');
        IF source_table IS NULL OR NOT EXISTS(SELECT 1 FROM public.projects WHERE id=(input.value->>'project_id')::uuid)
            OR NOT lodge_private.rules_watch((input.value->>'project_id')::uuid,input.value->>'resource_kind') THEN CONTINUE; END IF;
        FOR watched IN SELECT r.* FROM public.access_rules r WHERE r.project_id=(input.value->>'project_id')::uuid
            AND r.enabled AND r.kind IN ('classification','grant') AND coalesce(r.definition->>'target','record')='record'
            AND input.value->>'resource_kind'=ANY(r.watch_kinds)
        LOOP
            EXECUTE format('SELECT to_jsonb(r) FROM public.%I r WHERE r.project_id=$1 AND r.id=$2',source_table)
                INTO row_data USING watched.project_id,(input.value->>'resource_id')::uuid;
            IF (before IS NULL OR new_fork) AND input.value->>'change_type'<>'deleted'
                AND input.value->>'resource_id'<>input.value->>'logical_resource_id'
                AND (row_data IS NULL OR row_data->>'project_branch_id' IS DISTINCT FROM input.value->>'branch_id') THEN
                RAISE EXCEPTION 'The selected branch content is unavailable' USING ERRCODE='42501';
            END IF;
            -- A newly forked classification-only input remains unreviewed and
            -- held. Reattaching already trusted content cannot borrow that path.
            IF (before IS NOT NULL AND NOT new_fork) OR input.value->>'change_type'='deleted' OR watched.kind='grant'
                OR EXISTS(SELECT 1 FROM lodge_private.access_input_evidence evidence WHERE evidence.rule_id=watched.id
                    AND evidence.target_kind=input.value->>'resource_kind'
                    AND evidence.target_id=(input.value->>'resource_id')::uuid) THEN
                IF row_data IS NULL THEN
                    row_data:=jsonb_build_object('project_id',watched.project_id,'id',input.value->>'resource_id');
                END IF;
                IF NOT coalesce(lodge_private.grant_input_write_allowed(watched.project_id,input.value->>'resource_kind',row_data,
                    CASE watched.kind WHEN 'grant' THEN 'grant_inputs' ELSE 'classification_inputs' END,watched.id),false) THEN
                    RAISE EXCEPTION 'Changing protected branch inputs requires current authority or an approved source' USING ERRCODE='42501';
                END IF;
            END IF;
        END LOOP;
        PERFORM lodge_private.invalidate_rule_dependents((input.value->>'project_id')::uuid,input.value->>'resource_kind');
        PERFORM lodge_private.enqueue_record((input.value->>'tenant_id')::uuid,(input.value->>'project_id')::uuid,
            input.value->>'resource_kind',input.value->>'logical_resource_id');
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.guard_branch_access_input() FROM PUBLIC;
CREATE TRIGGER lodge_access_branch_input_changed AFTER INSERT OR UPDATE OR DELETE ON public.project_branch_changes
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_branch_access_input();
