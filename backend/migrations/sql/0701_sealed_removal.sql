-- Current authority is checked again at publication; neither an administrator
-- flag nor a caller-provided second person's ID supplies marking authority.
CREATE FUNCTION lodge_private.sealed_remove_authorized(p_project uuid,p_key uuid,p_actor uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH actor AS (
        SELECT u.id,u.is_admin,p.tenant_id FROM public.users u JOIN public.projects p ON p.id=p_project
        WHERE u.id=p_actor AND u.is_active
          AND (u.is_admin OR u.tenant_id IS NOT DISTINCT FROM p.tenant_id)
    ), groups AS (
        SELECT g.id FROM public.groups g JOIN public.group_members gm ON gm.group_id=g.id,actor a
        WHERE gm.user_id=a.id AND g.tenant_id IS NOT DISTINCT FROM a.tenant_id
          AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM a.tenant_id)
    ), tenant_roles AS (
        SELECT r.* FROM public.role_definitions r JOIN public.tenant_role_grants t ON t.role_id=r.id,actor a
        WHERE t.tenant_id IS NOT DISTINCT FROM a.tenant_id
          AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
          AND r.project_id IS NULL AND (t.user_id=a.id OR t.group_id IN (SELECT id FROM groups))
    ), roles AS (
        SELECT id FROM tenant_roles
        UNION SELECT r.id FROM public.role_definitions r JOIN public.project_members m ON m.role_id=r.id,actor a
          WHERE m.project_id=p_project AND m.user_id=a.id
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
            AND (r.project_id IS NULL OR r.project_id=p_project)
        UNION SELECT r.id FROM public.role_definitions r JOIN public.project_group_members m ON m.role_id=r.id,actor a
          WHERE m.project_id=p_project AND m.group_id IN (SELECT id FROM groups)
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
            AND (r.project_id IS NULL OR r.project_id=p_project)
    )
    SELECT EXISTS(SELECT 1 FROM actor a JOIN public.access_keys k ON k.id=p_key AND k.project_id=p_project
        JOIN public.access_key_authorities auth ON auth.project_id=p_project AND auth.dimension_id=k.dimension_id
        WHERE auth.may_remove AND (auth.key_id IS NULL OR auth.key_id=k.id)
          AND ((auth.holder_kind='user' AND auth.holder_id=a.id)
            OR (auth.holder_kind='group' AND auth.holder_id IN (SELECT id FROM groups))
            OR (auth.holder_kind='role' AND auth.holder_id IN (SELECT id FROM roles))))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.sealed_remove_authorized(uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_list_sealed_requirements(p_project uuid,p_limit integer DEFAULT 100,p_after uuid DEFAULT NULL,p_exact uuid DEFAULT NULL)
RETURNS SETOF jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF p_limit NOT BETWEEN 1 AND 101 OR NOT public.lodge_access_admin_write_allowed(p_project,'read',p_project::text) THEN
        RAISE EXCEPTION 'Access administration is required' USING ERRCODE='42501';
    END IF;
    RETURN QUERY SELECT jsonb_build_object('id',s.id,'target_kind',s.target_kind,'target_id',s.target_id,
        'property_name',s.property_name,'operation',s.operation,'key_id',s.key_id,'version',s.version,
        'evidence_digest',lodge_private.sealed_requirement_digest(s.id),'work_id',s.removal_work_id,
        'approvals',coalesce((SELECT jsonb_agg(jsonb_build_object('approval_id',a.id,'actor_id',a.actor_id,
            'display_name',u.display_name,'approved_at',a.approved_at,'reason',a.reason,
            'current',lodge_private.sealed_remove_authorized(p_project,s.key_id,a.actor_id)) ORDER BY a.approved_at)
            FROM lodge_private.sealed_removal_approvals a LEFT JOIN public.users u ON u.id=a.actor_id
            WHERE a.floor_id=s.id AND a.version=s.version AND a.withdrawn_at IS NULL
                AND a.evidence_digest=lodge_private.sealed_requirement_digest(s.id)),'[]'::jsonb))
    FROM lodge_private.sealed_requirements s WHERE s.project_id=p_project AND s.removed_at IS NULL
        AND (p_after IS NULL OR s.id>p_after) AND (p_exact IS NULL OR s.id=p_exact) ORDER BY s.id LIMIT p_limit;
END
$fn$;

CREATE FUNCTION lodge_approve_sealed_removal(p_project uuid,p_floor uuid,p_version bigint,p_digest text,p_reason text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.sealed_requirements%ROWTYPE;
    actor uuid:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    target text:=p_floor::text||':'||p_version::text||':'||p_digest; job uuid; approvals integer;
BEGIN
    SELECT * INTO saved FROM lodge_private.sealed_requirements WHERE id=p_floor AND project_id=p_project FOR UPDATE;
    IF NOT FOUND OR saved.removed_at IS NOT NULL OR saved.version<>p_version
       OR lodge_private.sealed_requirement_digest(p_floor) IS DISTINCT FROM p_digest
       OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
       OR NOT public.lodge_access_admin_write_allowed(p_project,'sealed.remove',target)
       OR NOT lodge_private.sealed_remove_authorized(p_project,saved.key_id,actor) THEN
        RAISE EXCEPTION 'Current removal authority and unchanged source evidence are required' USING ERRCODE='42501';
    END IF;
    INSERT INTO lodge_private.sealed_removal_approvals(floor_id,actor_id,version,evidence_digest,reason)
    VALUES(p_floor,actor,p_version,p_digest,p_reason) ON CONFLICT DO NOTHING;
    SELECT count(DISTINCT actor_id) INTO approvals FROM lodge_private.sealed_removal_approvals
    WHERE floor_id=p_floor AND version=p_version AND evidence_digest=p_digest AND withdrawn_at IS NULL
        AND lodge_private.sealed_remove_authorized(p_project,saved.key_id,actor_id);
    job:=saved.removal_work_id;
    IF approvals>=2 AND NOT EXISTS(SELECT 1 FROM public.access_work WHERE id=job
        AND payload->>'version'=p_version::text AND payload->>'evidence_digest'=p_digest
        AND status IN ('queued','running')) THEN
        UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
            finished_at=CASE WHEN status='queued' THEN clock_timestamp() ELSE finished_at END
        WHERE id=job AND status IN ('queued','running');
        job:=gen_random_uuid();
        INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
        SELECT job,tenant_id,id,'input_approve',jsonb_build_object('sealed_floor_id',p_floor,
            'version',p_version,'evidence_digest',p_digest),actor FROM public.projects WHERE id=p_project;
        UPDATE lodge_private.sealed_requirements SET removal_work_id=job WHERE id=p_floor;
    END IF;
    RETURN jsonb_build_object('status',CASE WHEN approvals>=2 THEN 'queued' ELSE 'pending' END,
        'floor_id',p_floor,'version',p_version,'evidence_digest',p_digest,'work_id',job,'approval_count',approvals);
END
$fn$;

CREATE FUNCTION lodge_withdraw_sealed_removal(p_project uuid,p_floor uuid,p_approval uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed uuid;
BEGIN
    PERFORM 1 FROM lodge_private.sealed_requirements WHERE id=p_floor AND project_id=p_project AND removed_at IS NULL FOR UPDATE;
    IF NOT FOUND OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
       OR NOT public.lodge_access_admin_write_allowed(p_project,'sealed.withdraw',p_approval::text) THEN
        RAISE EXCEPTION 'Authenticated approval withdrawal is required' USING ERRCODE='42501';
    END IF;
    UPDATE lodge_private.sealed_removal_approvals SET withdrawn_at=clock_timestamp()
    WHERE id=p_approval AND floor_id=p_floor AND actor_id::text=current_setting('lodge.principal_id',true)
        AND withdrawn_at IS NULL RETURNING id INTO changed;
    RETURN changed IS NOT NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_list_sealed_requirements(uuid,integer,uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_approve_sealed_removal(uuid,uuid,bigint,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_withdraw_sealed_removal(uuid,uuid,uuid) FROM PUBLIC;
DO $grants$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_list_sealed_requirements(uuid,integer,uuid,uuid),
        lodge_approve_sealed_removal(uuid,uuid,bigint,text,text),lodge_withdraw_sealed_removal(uuid,uuid,uuid) TO lodge_app;
END IF; END $grants$;

-- Worker-only publication. The exact persisted job, current source epoch and
-- both still-authorized people must agree inside the final transaction.
CREATE FUNCTION lodge_private.publish_sealed_removal(p_work uuid,p_attempt integer) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job public.access_work%ROWTYPE; saved lodge_private.sealed_requirements%ROWTYPE;
    floor uuid; source_table text; people integer;
BEGIN
    SELECT * INTO job FROM public.access_work WHERE id=p_work;
    floor:=(job.payload->>'sealed_floor_id')::uuid;
    SELECT * INTO saved FROM lodge_private.sealed_requirements WHERE id=floor AND project_id=job.project_id;
    IF NOT FOUND OR job.kind<>'input_approve' THEN
        RAISE EXCEPTION 'Sealed removal job is unavailable' USING ERRCODE='42501';
    END IF;
    source_table:=lodge_private.access_asset_table(saved.target_kind);
    EXECUTE format('SELECT 1 FROM public.%I WHERE project_id=$1 AND (id=$2 OR id IN '
        '(SELECT asset_id FROM lodge_private.asset_access_instances WHERE project_id=$1 AND asset_kind=$3 '
        'AND logical_asset_id=$2)) ORDER BY id FOR UPDATE',source_table)
        USING saved.project_id,saved.target_id,saved.target_kind;
    PERFORM pg_advisory_xact_lock(hashtextextended(saved.project_id::text,1963));
    SELECT * INTO saved FROM lodge_private.sealed_requirements WHERE id=floor FOR UPDATE;
    IF saved.removed_at IS NOT NULL THEN
        IF saved.removal_work_id=job.id THEN RETURN floor; END IF;
        RAISE EXCEPTION 'Sealed removal was superseded' USING ERRCODE='42501';
    END IF;
    IF saved.removal_work_id IS DISTINCT FROM job.id OR saved.version<>(job.payload->>'version')::bigint
       OR lodge_private.sealed_requirement_digest(floor) IS DISTINCT FROM job.payload->>'evidence_digest' THEN
        RAISE EXCEPTION 'The sealed source changed. Review its current version.' USING ERRCODE='42501';
    END IF;
    SELECT count(DISTINCT actor_id) INTO people FROM lodge_private.sealed_removal_approvals
    WHERE floor_id=floor AND version=saved.version AND withdrawn_at IS NULL
        AND evidence_digest=job.payload->>'evidence_digest'
        AND lodge_private.sealed_remove_authorized(saved.project_id,saved.key_id,actor_id);
    IF people<2 THEN RAISE EXCEPTION 'Two current independent approvals are required' USING ERRCODE='42501'; END IF;
    UPDATE lodge_private.sealed_requirements SET removed_at=clock_timestamp() WHERE id=floor;
    IF saved.operation<>'read' THEN
        DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=saved.project_id
            AND target_kind=saved.target_kind AND target_id=saved.target_id AND source_kind='steward' AND source_id=floor;
    ELSIF saved.property_name<>'' THEN
        DELETE FROM lodge_private.property_rule_contributions WHERE project_id=saved.project_id
            AND target_kind=saved.target_kind AND target_id=saved.target_id AND rule_id=floor;
        PERFORM lodge_private.refresh_property_projection(saved.project_id,saved.target_kind,saved.target_id);
    ELSE
        PERFORM public.lodge_set_access_contributions(saved.project_id,'direct',floor,jsonb_build_array(
            jsonb_build_object('target_kind',saved.target_kind,'target_id',saved.target_id,'tuple_id',NULL)));
    END IF;
    -- This lock is deliberately last, so cancel remains writable during work.
    PERFORM 1 FROM public.access_work WHERE id=p_work AND status='running' AND attempts=p_attempt
        AND lease_until>statement_timestamp() FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Sealed removal was cancelled or lost its lease' USING ERRCODE='42501'; END IF;
    RETURN floor;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.publish_sealed_removal(uuid,integer) FROM PUBLIC;
