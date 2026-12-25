-- Derived survivors and reasoned archives.
--
-- A survivor's displayed properties and aliases are derived from its own
-- values plus its members' at activation, so splitting a member off can take
-- back exactly what it contributed. entities.fold_provenance records, per
-- folded name, the member it came from and a hash of the value as folded: a
-- recompute strips an entry only while the stored value still hashes the same
-- (a value the survivor has since been given by its own source stays), and
-- only while the member row still exists (a purged member's values stay).
-- Keys: property:NAME, alias:NAME and series:NAME are rewritten by every
-- activation recompute. profile:... keys are written by the profile fold
-- below and removed by lodge_unfold_entity_profile_edits when a split
-- releases the member. Each entry is [member id, value hash].
--
-- entities.archived_reason says why a row is archived. The merge apply
-- writes 'merge' for the members it retires and a split restores only
-- those, so an entity a person (or a source removal, or a purge) archived
-- before the merge stays archived. The trigger keeps live rows reasonless
-- whoever clears archived_at. Rows archived by a merge today are backfilled.


CREATE OR REPLACE FUNCTION public.lodge_entity_archive_reason() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NEW.archived_at IS NULL THEN NEW.archived_reason:=NULL; END IF;
    RETURN NEW;
END
$fn$;

-- Released member values (0799), now recorded for a later split.
CREATE OR REPLACE FUNCTION lodge_private.fold_released_member_values(p_project uuid,p_member uuid,p_names text[])
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE member public.entities; target record; fill jsonb;
BEGIN
    IF coalesce(cardinality(p_names),0)=0 THEN RETURN; END IF;
    SELECT * INTO member FROM public.entities WHERE id=p_member AND project_id=p_project;
    IF NOT FOUND THEN RETURN; END IF;
    -- Main's active revision writes Main's survivors and a branch's active
    -- revision writes that branch's own rows, never a Main row it inherits.
    FOR target IN
        SELECT survivor.id, survivor.properties::jsonb AS properties
        FROM (
            SELECT p.active_entity_graph_revision_id AS revision_id, NULL::uuid AS branch_id
            FROM public.projects p WHERE p.id=p_project
              AND p.active_entity_graph_revision_id IS NOT NULL
            UNION ALL
            SELECT b.active_entity_graph_revision_id, b.id
            FROM public.project_branches b WHERE b.project_id=p_project
              AND b.active_entity_graph_revision_id IS NOT NULL
        ) active
        JOIN public.entity_graph_effective_memberships m
          ON m.revision_id=active.revision_id AND m.member_entity_id=p_member
        JOIN public.entities survivor
          ON survivor.id=m.canonical_entity_id AND survivor.project_id=p_project
         AND survivor.project_branch_id IS NOT DISTINCT FROM active.branch_id
        WHERE m.canonical_entity_id<>p_member
          AND (member.access_tuple_id IS NULL
               OR member.access_tuple_id=survivor.access_tuple_id)
        ORDER BY survivor.id
        FOR UPDATE OF survivor
    LOOP
        SELECT jsonb_object_agg(name, member.properties::jsonb->name) INTO fill
        FROM unnest(p_names) name
        WHERE member.properties::jsonb ? name
          AND member.properties::jsonb->name NOT IN ('null'::jsonb,'""'::jsonb)
          AND coalesce(target.properties->name,'null'::jsonb) IN ('null'::jsonb,'""'::jsonb)
          AND NOT EXISTS (SELECT 1 FROM public.entity_restricted_properties r
              WHERE r.entity_id=target.id AND r.property_name=name);
        IF fill IS NULL THEN CONTINUE; END IF;
        -- Record the fill so splitting this member off takes exactly it back out.
        UPDATE public.entities SET properties=coalesce(properties::jsonb,'{}')||fill,
            fold_provenance=CASE WHEN jsonb_typeof(fold_provenance)='object'
                                 THEN fold_provenance ELSE '{}'::jsonb END
                || (SELECT jsonb_object_agg('property:'||filled.key,
                        jsonb_build_array(p_member::text,md5(filled.value::text)))
                    FROM jsonb_each(fill) filled)
        WHERE id=target.id;
        PERFORM lodge_private.project_property_values(p_project,'entity',target.id);
    END LOOP;
END
$fn$;

-- Profile edit fold (0798), now recording what each member filled.
CREATE OR REPLACE FUNCTION public.lodge_fold_entity_profile_edits(p_project uuid,p_survivor uuid,p_members uuid[])
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE survivor public.entities; saved public.entity_profiles; incoming public.entity_profiles;
    member public.entities; overrides jsonb; actions jsonb;
    incoming_overrides jsonb; incoming_actions jsonb; folded integer:=0;
    principal boolean:=public.lodge_has_access_principal();
    survivor_logical uuid; member_logical uuid; survivor_fields uuid; member_fields uuid;
    provenance jsonb; field record;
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
    provenance:=CASE WHEN jsonb_typeof(survivor.fold_provenance)='object'
                     THEN survivor.fold_provenance ELSE '{}'::jsonb END;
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
        -- Record what this member fills, so splitting it off takes exactly that back out.
        FOR field IN SELECT key,value FROM jsonb_each(coalesce(incoming_overrides->'properties','{}')) LOOP
            IF NOT coalesce(overrides->'properties','{}') ? field.key THEN
                provenance:=provenance||jsonb_build_object('profile:override:'||field.key,
                    jsonb_build_array(member.id::text,md5(field.value::text)));
            END IF;
        END LOOP;
        IF NOT overrides ? 'summary' AND incoming_overrides ? 'summary' THEN
            provenance:=provenance||jsonb_build_object('profile:summary',
                jsonb_build_array(member.id::text,md5((incoming_overrides->'summary')::text)));
        END IF;
        FOR field IN SELECT key,value FROM jsonb_each(coalesce(incoming_actions->'properties','{}')) LOOP
            IF NOT coalesce(actions->'properties','{}') ? field.key THEN
                provenance:=provenance||jsonb_build_object('profile:action:'||field.key,
                    jsonb_build_array(member.id::text,md5(field.value::text)));
            END IF;
        END LOOP;
        FOR field IN SELECT key,value FROM jsonb_each(coalesce(incoming_actions->'provenance','{}')) LOOP
            IF NOT coalesce(actions->'provenance','{}') ? field.key THEN
                provenance:=provenance||jsonb_build_object('profile:actionprov:'||field.key,
                    jsonb_build_array(member.id::text,md5(field.value::text)));
            END IF;
        END LOOP;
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
    UPDATE public.entities SET fold_provenance=provenance WHERE id=p_survivor;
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

CREATE OR REPLACE FUNCTION public.lodge_unfold_entity_profile_edits(p_project uuid,p_survivor uuid,
    p_members uuid[])
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE survivor public.entities; saved public.entity_profiles; overrides jsonb; actions jsonb;
    provenance jsonb; entry record; held jsonb; removed integer:=0; dropped integer:=0;
    principal boolean:=public.lodge_has_access_principal();
BEGIN
    -- Both checks run before any answer, so a caller learns nothing about
    -- rows outside its tenant or its write access from how this returns.
    IF nullif(current_setting('lodge.tenant_id',true),'') IS NOT NULL
            AND (SELECT tenant_id FROM public.projects WHERE id=p_project)::text
                IS DISTINCT FROM current_setting('lodge.tenant_id',true) THEN
        RAISE EXCEPTION 'The selected content is not available for this operation' USING ERRCODE='42501';
    END IF;
    IF principal THEN
        PERFORM public.lodge_admitted_tuple_evidence(p_project,'entity',p_survivor,'write','{}');
    END IF;
    SELECT * INTO survivor FROM public.entities WHERE id=p_survivor AND project_id=p_project;
    IF NOT FOUND THEN RETURN 0; END IF;
    provenance:=CASE WHEN jsonb_typeof(survivor.fold_provenance)='object'
                     THEN survivor.fold_provenance ELSE '{}'::jsonb END;
    IF NOT EXISTS(SELECT 1 FROM jsonb_each(provenance) e WHERE e.key LIKE 'profile:%'
            AND NOT ((e.value->>0)::uuid=ANY(coalesce(p_members,'{}')))) THEN
        RETURN 0;
    END IF;
    SELECT * INTO saved FROM public.entity_profiles WHERE project_id=p_project
        AND entity_id=p_survivor AND project_branch_id IS NOT DISTINCT FROM survivor.project_branch_id;
    overrides:=coalesce(saved.user_overrides,'{}');
    actions:=coalesce(saved.action_writeback,'{}');
    -- An entry whose member is no longer merged in is released. The edit
    -- leaves the survivor only while it still holds the folded value: an
    -- edit made on the survivor since then is the survivor's own.
    FOR entry IN SELECT e.key,e.value FROM jsonb_each(provenance) e WHERE e.key LIKE 'profile:%'
            AND NOT ((e.value->>0)::uuid=ANY(coalesce(p_members,'{}'))) ORDER BY e.key LOOP
        IF NOT EXISTS(SELECT 1 FROM public.entities WHERE id=(entry.value->>0)::uuid) THEN
            -- A purged member's edit has no other copy: it stays, and only
            -- the provenance entry goes.
            NULL;
        ELSIF entry.key='profile:summary' THEN
            IF md5((overrides->'summary')::text)=entry.value->>1 THEN
                overrides:=overrides-'summary'; removed:=removed+1;
            END IF;
        ELSIF entry.key LIKE 'profile:override:%' THEN
            held:=overrides->'properties'->substr(entry.key,length('profile:override:')+1);
            IF held IS NOT NULL AND md5(held::text)=entry.value->>1 THEN
                overrides:=jsonb_set(overrides,'{properties}',
                    (overrides->'properties')-substr(entry.key,length('profile:override:')+1));
                removed:=removed+1;
            END IF;
        ELSIF entry.key LIKE 'profile:action:%' THEN
            held:=actions->'properties'->substr(entry.key,length('profile:action:')+1);
            IF held IS NOT NULL AND md5(held::text)=entry.value->>1 THEN
                actions:=jsonb_set(actions,'{properties}',
                    (actions->'properties')-substr(entry.key,length('profile:action:')+1));
                removed:=removed+1;
            END IF;
        ELSIF entry.key LIKE 'profile:actionprov:%' THEN
            held:=actions->'provenance'->substr(entry.key,length('profile:actionprov:')+1);
            IF held IS NOT NULL AND md5(held::text)=entry.value->>1 THEN
                actions:=jsonb_set(actions,'{provenance}',
                    (actions->'provenance')-substr(entry.key,length('profile:actionprov:')+1));
                removed:=removed+1;
            END IF;
        END IF;
        provenance:=provenance-entry.key;
        dropped:=dropped+1;
    END LOOP;
    IF overrides->'properties'='{}' THEN overrides:=overrides-'properties'; END IF;
    IF actions->'properties'='{}' THEN actions:=actions-'properties'; END IF;
    IF actions->'provenance'='{}' THEN actions:=actions-'provenance'; END IF;
    UPDATE public.entities SET fold_provenance=nullif(provenance,'{}'::jsonb) WHERE id=p_survivor;
    IF removed>0 AND saved.id IS NOT NULL THEN
        UPDATE public.entity_profiles SET user_overrides=overrides,action_writeback=actions,
            freshness_status='stale',updated_at=now() WHERE id=saved.id;
    END IF;
    -- A remaining member whose edit lost the gap to the released one fills it now.
    IF dropped>0 AND cardinality(coalesce(p_members,'{}'))>0 THEN
        PERFORM public.lodge_fold_entity_profile_edits(p_project,p_survivor,p_members);
        -- The fold writes empty edit layers when it had nothing to add.
        IF saved.id IS NOT NULL THEN
            UPDATE public.entity_profiles SET
                user_overrides=(SELECT coalesce(jsonb_object_agg(k.key,k.value),'{}')
                                FROM jsonb_each(user_overrides) k WHERE k.value<>'{}'::jsonb),
                action_writeback=(SELECT coalesce(jsonb_object_agg(k.key,k.value),'{}')
                                  FROM jsonb_each(action_writeback) k WHERE k.value<>'{}'::jsonb)
                WHERE id=saved.id;
        END IF;
    END IF;
    RETURN removed;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_unfold_entity_profile_edits(uuid,uuid,uuid[]) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_unfold_entity_profile_edits(uuid,uuid,uuid[]) TO lodge_app;
    END IF;
END
$grants$;
