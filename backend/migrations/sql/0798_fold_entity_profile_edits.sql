-- Carry merged members' human profile edits to their survivor without
-- reading them through the reviewer. A reviewer who cannot read every
-- protected input cannot see the members' profile rows, yet the edits must
-- not be stranded behind the merge. Only the edit layers move (user
-- overrides, action writeback), never a member's materialized values, and
-- only from members whose record requirement is none or exactly the
-- survivor's. The survivor's own edits win; members fill gaps in id order.
-- The survivor's profile is left stale for the next reader allowed to
-- rebuild it.
-- A member's edit to a property protected on the member reaches the
-- survivor only under the same requirement there. Profile rows are hidden by
-- their own entity's field rules, so an override folded onto a survivor
-- without that protection would reach every reader of the survivor.
CREATE FUNCTION lodge_private.field_requirement(p_project uuid,p_target uuid,p_property text)
RETURNS uuid LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT public.lodge_combine_access_tuples(p_project,array_agg(tuple_id))
    FROM lodge_private.property_rule_contributions
    WHERE project_id=p_project AND target_kind='entity' AND target_id=p_target
      AND (p_property IS NULL OR property_name=p_property)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.field_requirement(uuid,uuid,text) FROM PUBLIC;

CREATE FUNCTION lodge_private.foldable_profile_properties(p_project uuid,p_member uuid,
    p_survivor uuid,p_properties jsonb)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(jsonb_object_agg(field.key,field.value),'{}')
    FROM jsonb_each(coalesce(p_properties,'{}')) field
    WHERE lodge_private.field_requirement(p_project,p_member,field.key) IS NULL
       OR lodge_private.field_requirement(p_project,p_member,field.key)
          IS NOT DISTINCT FROM lodge_private.field_requirement(p_project,p_survivor,field.key)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.foldable_profile_properties(uuid,uuid,uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION public.lodge_fold_entity_profile_edits(p_project uuid,p_survivor uuid,p_members uuid[])
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE survivor public.entities; saved public.entity_profiles; incoming public.entity_profiles;
    member public.entities; overrides jsonb; actions jsonb;
    incoming_overrides jsonb; incoming_actions jsonb; folded integer:=0;
    principal boolean:=public.lodge_has_access_principal();
    survivor_logical uuid; member_logical uuid; survivor_fields uuid; member_fields uuid;
BEGIN
    -- A person's merge must be allowed to write every record it touches. A
    -- call without a principal is the resolution worker applying a revision
    -- as the system. The function returns no values either way.
    IF principal THEN
        PERFORM public.lodge_admitted_tuple_evidence(p_project,'entity',p_survivor,'write','{}');
    END IF;
    SELECT * INTO survivor FROM public.entities WHERE id=p_survivor AND project_id=p_project;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'survivor % is not in project %',p_survivor,p_project;
    END IF;
    -- A session scoped to a tenant folds only that tenant's records.
    IF nullif(current_setting('lodge.tenant_id',true),'') IS NOT NULL
            AND (SELECT tenant_id FROM public.projects WHERE id=p_project)::text
                IS DISTINCT FROM current_setting('lodge.tenant_id',true) THEN
        RAISE EXCEPTION 'The selected content is not available for this operation' USING ERRCODE='42501';
    END IF;
    -- A branch working copy without its own profile starts from the profile
    -- it inherits from Main, so the fold never drops the survivor's own edits.
    survivor_logical:=lodge_private.logical_access_target(p_project,'entity',p_survivor);
    survivor_fields:=lodge_private.field_requirement(p_project,survivor_logical,NULL);
    SELECT * INTO saved FROM public.entity_profiles WHERE project_id=p_project
        AND entity_id IN (p_survivor,survivor_logical)
        AND (project_branch_id IS NULL
             OR project_branch_id IS NOT DISTINCT FROM survivor.project_branch_id)
        ORDER BY (entity_id=p_survivor AND project_branch_id IS NOT DISTINCT FROM
                  survivor.project_branch_id) DESC,
                 (project_branch_id IS NOT NULL) DESC
        LIMIT 1;
    overrides:=coalesce(saved.user_overrides,'{}');
    actions:=coalesce(saved.action_writeback,'{}');
    FOR member IN SELECT * FROM public.entities WHERE project_id=p_project
            AND id=ANY(p_members) AND id<>p_survivor ORDER BY id LOOP
        IF member.access_tuple_id IS NOT NULL
                AND member.access_tuple_id IS DISTINCT FROM survivor.access_tuple_id THEN
            CONTINUE;
        END IF;
        IF principal THEN
            PERFORM public.lodge_admitted_tuple_evidence(p_project,'entity',member.id,'write','{}');
        END IF;
        member_logical:=lodge_private.logical_access_target(p_project,'entity',member.id);
        SELECT * INTO incoming FROM public.entity_profiles WHERE project_id=p_project
            AND entity_id IN (member.id,member_logical)
            AND (project_branch_id IS NULL
                 OR project_branch_id IS NOT DISTINCT FROM survivor.project_branch_id)
            ORDER BY (entity_id=member.id) DESC,(project_branch_id IS NOT NULL) DESC LIMIT 1;
        IF NOT FOUND THEN CONTINUE; END IF;
        incoming_overrides:=coalesce(incoming.user_overrides,'{}');
        incoming_actions:=coalesce(incoming.action_writeback,'{}');
        -- Edits to properties protected on the member stay on the member.
        incoming_overrides:=jsonb_set(incoming_overrides,'{properties}',
            lodge_private.foldable_profile_properties(p_project,member_logical,survivor_logical,
                incoming_overrides->'properties'));
        incoming_actions:=jsonb_set(incoming_actions,'{properties}',
            lodge_private.foldable_profile_properties(p_project,member_logical,survivor_logical,
                incoming_actions->'properties'));
        incoming_actions:=jsonb_set(incoming_actions,'{provenance}',
            lodge_private.foldable_profile_properties(p_project,member_logical,survivor_logical,
                incoming_actions->'provenance'));
        -- A written summary may describe any protected input of the member.
        member_fields:=lodge_private.field_requirement(p_project,member_logical,NULL);
        IF member_fields IS NOT NULL AND member_fields IS DISTINCT FROM survivor_fields THEN
            incoming_overrides:=incoming_overrides-'summary';
        END IF;
        IF incoming_overrides->'properties'='{}' THEN
            incoming_overrides:=incoming_overrides-'properties';
        END IF;
        IF incoming_actions->'properties'='{}' THEN
            incoming_actions:=incoming_actions-'properties';
        END IF;
        IF incoming_actions->'provenance'='{}' THEN
            incoming_actions:=incoming_actions-'provenance';
        END IF;
        IF incoming_overrides='{}' AND incoming_actions='{}' THEN CONTINUE; END IF;
        overrides:=overrides||jsonb_build_object('properties',
            coalesce(incoming_overrides->'properties','{}')||coalesce(overrides->'properties','{}'));
        IF NOT overrides ? 'summary' AND incoming_overrides ? 'summary' THEN
            overrides:=overrides||jsonb_build_object('summary',incoming_overrides->'summary');
        END IF;
        actions:=actions||jsonb_build_object(
            'properties',coalesce(incoming_actions->'properties','{}')||coalesce(actions->'properties','{}'),
            'provenance',coalesce(incoming_actions->'provenance','{}')||coalesce(actions->'provenance','{}'));
        folded:=folded+1;
    END LOOP;
    IF folded=0 THEN RETURN 0; END IF;
    IF saved.id IS NULL THEN
        INSERT INTO public.entity_profiles(id,tenant_id,project_id,project_branch_id,entity_id,
            display_name,user_overrides,action_writeback,freshness_status,source_fingerprint,
            materialized_at,created_at,updated_at)
        VALUES(gen_random_uuid(),survivor.tenant_id,p_project,survivor.project_branch_id,p_survivor,
            left(survivor.canonical_name,512),overrides,actions,'stale','',now(),now(),now());
    ELSIF saved.entity_id<>p_survivor
            OR saved.project_branch_id IS DISTINCT FROM survivor.project_branch_id THEN
        -- Inherited from Main: Main's row stays as it is; the branch gets
        -- its own copy carrying the folded edits.
        saved.id:=gen_random_uuid();
        saved.entity_id:=p_survivor;
        saved.project_branch_id:=survivor.project_branch_id;
        saved.user_overrides:=overrides;
        saved.action_writeback:=actions;
        saved.freshness_status:='stale';
        saved.created_at:=now();
        saved.updated_at:=now();
        INSERT INTO public.entity_profiles SELECT saved.*;
    ELSE
        UPDATE public.entity_profiles SET user_overrides=overrides,action_writeback=actions,
            freshness_status='stale',updated_at=now()
            WHERE id=saved.id;
    END IF;
    RETURN folded;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_fold_entity_profile_edits(uuid,uuid,uuid[]) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_fold_entity_profile_edits(uuid,uuid,uuid[]) TO lodge_app;
    END IF;
END
$grants$;
