-- This receiver changes only selected current overrides. It never returns a
-- cache row or grants the caller access to an unselected property.
CREATE FUNCTION lodge_private.current_profile_authority_digest(p_project uuid,p_key uuid)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(convert_to(jsonb_build_object(
        'authority',lodge_private.aggregate_authority_inputs(p_project,
            nullif(current_setting('lodge.principal_id',true),'')::uuid),
        'groups',(SELECT jsonb_agg(to_jsonb(g) ORDER BY g.id) FROM public.groups g
            JOIN public.group_members m ON m.group_id=g.id
            WHERE m.user_id::text=current_setting('lodge.principal_id',true)),
        'service',(SELECT to_jsonb(a) FROM public.service_accounts a
            WHERE a.id::text=current_setting('lodge.principal_id',true)
                AND current_setting('lodge.principal_kind',true)='service_account'),
        'credential',(SELECT to_jsonb(k) FROM public.api_keys k WHERE k.id=p_key)
    )::text,'UTF8'),'sha256'),'hex')
$fn$;

CREATE FUNCTION lodge_current_profile_edit_context(p_project uuid,p_entity uuid,p_key uuid)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE target public.entities%ROWTYPE;
BEGIN
    SELECT * INTO target FROM public.entities WHERE id=p_entity AND project_id=p_project;
    IF target.id IS NULL OR NOT lodge_private.transfer_principal_current(p_project)
        OR current_setting('lodge.principal_kind',true) NOT IN ('user','service_account')
        OR target.tenant_id::text IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'') THEN
        RAISE EXCEPTION 'Current profile edit unavailable' USING ERRCODE='42501'; END IF;
    -- Only the caller's own credential in this tenant can be described.
    IF p_key IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.api_keys k WHERE k.id=p_key
        AND (k.tenant_id IS NULL OR k.tenant_id=target.tenant_id)
        AND CASE current_setting('lodge.principal_kind',true)
            WHEN 'user' THEN k.user_id::text=current_setting('lodge.principal_id',true)
            WHEN 'service_account' THEN k.service_account_id::text=current_setting('lodge.principal_id',true)
            ELSE false END) THEN
        RAISE EXCEPTION 'Current profile edit unavailable' USING ERRCODE='42501'; END IF;
    PERFORM public.lodge_admitted_tuple_evidence(p_project,'entity',p_entity,'read',ARRAY[]::text[]);
    RETURN jsonb_build_object('transaction',pg_current_xact_id()::text,'backend',pg_backend_pid(),
        'actor',current_setting('lodge.principal_id',true),'principal_kind',current_setting('lodge.principal_kind',true),
        'tenant',target.tenant_id,'project',p_project,'entity',p_entity,'branch',target.project_branch_id,
        'key',p_key,'key_facts',(SELECT jsonb_build_object('scopes',k.scopes,'project_ids',k.project_ids,
            'user_id',k.user_id,'service_account_id',k.service_account_id,'tenant_id',k.tenant_id,
            'rate_limit_per_minute',k.rate_limit_per_minute,'revoked_at',k.revoked_at,'expires_at',k.expires_at,
            'rotation_grace_until',k.rotation_grace_until) FROM public.api_keys k WHERE k.id=p_key),'authority',lodge_private.current_profile_authority_digest(p_project,p_key));
END
$fn$;

CREATE FUNCTION lodge_patch_current_profile(p_payload text,p_signature text,p_patch text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; patch jsonb:=p_patch::jsonb; target public.entities%ROWTYPE;
    project uuid; source public.entity_profiles%ROWTYPE; existing public.entity_profiles%ROWTYPE;
    selected text[]; overridden jsonb; logical_id uuid; action jsonb; provenance jsonb;
    changed text[]; suppressed text[]; field record; prior jsonb; run public.ontology_operation_runs;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:current-profile-edit');
    project:=(claim->>'project')::uuid;
    IF claim->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR claim->>'backend' IS DISTINCT FROM pg_backend_pid()::text
        OR claim->>'actor' IS DISTINCT FROM nullif(current_setting('lodge.principal_id',true),'')
        OR claim->>'principal_kind' IS DISTINCT FROM nullif(current_setting('lodge.principal_kind',true),'')
        OR claim->>'tenant' IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
        OR claim->>'patch_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_patch,'UTF8'),'sha256'),'hex')
        OR jsonb_typeof(patch) IS DISTINCT FROM 'object'
        OR EXISTS(SELECT 1 FROM jsonb_object_keys(patch) k WHERE k NOT IN
            ('display_name','summary','aliases','properties','updated_by','updated_at'))
        OR patch->>'updated_by' IS DISTINCT FROM claim->>'edit_actor' THEN
        RAISE EXCEPTION 'Exact current profile edit required' USING ERRCODE='42501'; END IF;
    -- Share the configuration-writer fence, then serialize this entity's cache
    -- patch with the ordinary materializer. No cache payload leaves this call.
    PERFORM pg_advisory_xact_lock(hashtextextended(project::text,1963));
    PERFORM pg_advisory_xact_lock(hashtextextended('entity_profile:'||(claim->>'entity'),0));
    IF claim->>'principal_kind'='user' THEN
        PERFORM id FROM public.users WHERE id=(claim->>'actor')::uuid FOR SHARE;
    ELSIF claim->>'principal_kind'='service_account' THEN
        PERFORM id FROM public.service_accounts WHERE id=(claim->>'actor')::uuid FOR SHARE;
    ELSE RAISE EXCEPTION 'Current editing principal required' USING ERRCODE='42501'; END IF;
    IF claim->>'key' IS NOT NULL THEN
        PERFORM id FROM public.api_keys WHERE id=(claim->>'key')::uuid FOR SHARE;
        IF NOT EXISTS(SELECT 1 FROM public.api_keys k WHERE k.id=(claim->>'key')::uuid
            AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at>clock_timestamp())
            AND (k.rotation_grace_until IS NULL OR k.rotation_grace_until>clock_timestamp())) THEN
            RAISE EXCEPTION 'Current editing credential required' USING ERRCODE='42501'; END IF;
    END IF;
    SELECT * INTO target FROM public.entities WHERE id=(claim->>'entity')::uuid AND project_id=project FOR UPDATE;
    IF target.id IS NULL OR target.project_branch_id::text IS DISTINCT FROM claim->>'branch'
        OR target.tenant_id::text IS DISTINCT FROM claim->>'tenant'
        OR NOT lodge_private.transfer_principal_current(project)
        OR claim->>'authority' IS DISTINCT FROM lodge_private.current_profile_authority_digest(project,(claim->>'key')::uuid) THEN
        RAISE EXCEPTION 'Current profile authority changed' USING ERRCODE='42501'; END IF;
    selected:=ARRAY(SELECT jsonb_object_keys(coalesce(patch->'properties','{}'::jsonb)))
        || CASE WHEN patch ? 'display_name' THEN ARRAY['display_name','canonical_name'] ELSE ARRAY[]::text[] END
        || CASE WHEN patch ? 'aliases' THEN ARRAY['aliases'] ELSE ARRAY[]::text[] END;
    IF patch ? 'summary' THEN selected:=NULL; END IF;
    PERFORM public.lodge_admitted_tuple_evidence(project,'entity',target.id,'write',selected);
    SELECT * INTO existing FROM public.entity_profiles WHERE entity_id=target.id
        AND project_id=project AND project_branch_id IS NOT DISTINCT FROM target.project_branch_id FOR UPDATE;
    IF existing.id IS NULL THEN
        logical_id:=lodge_private.logical_access_target(project,'entity',target.id);
        IF logical_id<>target.id THEN
            -- A canonical branch fork inherits its current Main override state,
            -- including fields this editor cannot disclose. It adds no grant.
            SELECT p.* INTO source FROM public.entity_profiles p WHERE p.entity_id=logical_id AND p.project_id=project
                AND (%MAIN_PROFILE%)
                ORDER BY p.updated_at DESC LIMIT 1 FOR SHARE;
        END IF;
        INSERT INTO public.entity_profiles(id,created_at,updated_at,tenant_id,project_id,project_branch_id,entity_id,
            display_name,summary,profile_properties,claim_groups,conflicts,provenance_summary,source_counts,
            generated_fields,user_overrides,action_writeback,user_override_fields,freshness_status,
            source_fingerprint,materialized_at,last_source_at,last_user_edit_at,projection_run_id,access_tuple_id)
        VALUES(public.gen_random_uuid(),now(),now(),target.tenant_id,project,target.project_branch_id,target.id,
            coalesce(source.display_name,target.canonical_name),coalesce(source.summary,''),
            coalesce(source.profile_properties,'{}'),coalesce(source.claim_groups,'[]'),coalesce(source.conflicts,'[]'),
            coalesce(source.provenance_summary,'{}'),coalesce(source.source_counts,'{}'),coalesce(source.generated_fields,'{}'),
            coalesce(source.user_overrides,'{}'),coalesce(source.action_writeback,'{}'),coalesce(source.user_override_fields,'[]'),
            'stale',coalesce(source.source_fingerprint,''),coalesce(source.materialized_at,now()),source.last_source_at,
            source.last_user_edit_at,source.projection_run_id,source.access_tuple_id) RETURNING * INTO existing;
    END IF;
    IF claim->>'profile_layer'='action' THEN
        IF EXISTS(SELECT 1 FROM jsonb_object_keys(patch) k WHERE k NOT IN ('properties','updated_by','updated_at'))
            OR jsonb_typeof(patch->'properties') IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'Exact action property patch required' USING ERRCODE='42501'; END IF;
        IF claim->>'operation_run' IS NOT NULL THEN
            SELECT * INTO run FROM public.ontology_operation_runs WHERE id=(claim->>'operation_run')::uuid;
            IF run.id IS NULL OR run.project_id<>project OR run.tenant_id IS DISTINCT FROM target.tenant_id
                OR coalesce(run.approved_by,run.executed_by,run.proposed_by)::text IS DISTINCT FROM claim->>'actor' THEN
                RAISE EXCEPTION 'Current operation authorizer required' USING ERRCODE='42501'; END IF;
        END IF;
        action:=coalesce(existing.action_writeback,'{}');
        provenance:=coalesce(action->'provenance','{}'); changed:='{}'; suppressed:='{}';
        FOR field IN SELECT key,value FROM jsonb_each(patch->'properties') LOOP
            provenance:=provenance||jsonb_build_object(field.key,jsonb_build_object(
                'operation_run_id',claim->>'operation_run','actor_id',claim->>'edit_actor',
                'written_at',patch->>'updated_at','suppressed_by_user_override',
                coalesce(existing.user_overrides->'properties','{}') ? field.key));
            IF coalesce(existing.user_overrides->'properties','{}') ? field.key THEN
                suppressed:=array_append(suppressed,field.key);
            ELSE
                SELECT coalesce((SELECT value FROM public.entity_restricted_properties
                    WHERE entity_id=target.id AND property_name=field.key),target.properties::jsonb->field.key) INTO prior;
                IF prior IS DISTINCT FROM field.value THEN changed:=array_append(changed,field.key); END IF;
            END IF;
        END LOOP;
        action:=action||jsonb_build_object('properties',coalesce(action->'properties','{}')||(patch->'properties'),
            'provenance',provenance);
        UPDATE public.entity_profiles SET action_writeback=action,freshness_status='stale',updated_at=now()
            WHERE id=existing.id;
        UPDATE public.entities SET properties=coalesce(properties::jsonb,'{}')||coalesce((
            SELECT jsonb_object_agg(key,value) FROM jsonb_each(patch->'properties')
            WHERE NOT key=ANY(suppressed)),'{}'::jsonb) WHERE id=target.id;
        RETURN jsonb_build_object('changed',to_jsonb(changed),'suppressed',to_jsonb(suppressed));
    END IF;
    overridden:=coalesce(existing.user_overrides,'{}') || (patch-'properties');
    IF patch ? 'properties' THEN
        IF jsonb_typeof(patch->'properties') IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'Exact property patch required' USING ERRCODE='42501'; END IF;
        overridden:=jsonb_set(overridden,'{properties}',coalesce(existing.user_overrides->'properties','{}')||(patch->'properties'));
    END IF;
    UPDATE public.entity_profiles SET user_overrides=overridden,last_user_edit_at=(patch->>'updated_at')::timestamp,
        freshness_status='stale',updated_at=now() WHERE id=existing.id;
    RETURN '{}'::jsonb;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.current_profile_authority_digest(uuid,uuid),
    lodge_current_profile_edit_context(uuid,uuid,uuid),lodge_patch_current_profile(text,text,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_current_profile_edit_context(uuid,uuid,uuid),
        lodge_patch_current_profile(text,text,text) TO lodge_app;
END IF; END $grant$;
