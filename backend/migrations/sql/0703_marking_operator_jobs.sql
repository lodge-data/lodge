CREATE FUNCTION lodge_private.marking_work_scope(p_project uuid,p_key uuid,p_work uuid)
RETURNS text LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN w.kind='input_approve' AND EXISTS(SELECT 1 FROM lodge_private.sealed_requirements s
            WHERE s.id::text=w.payload->>'sealed_floor_id' AND s.project_id=p_project AND s.key_id=p_key) THEN 'remove'
        WHEN w.kind='rule_apply' AND EXISTS(SELECT 1 FROM public.access_rules r
            WHERE r.id=w.rule_id AND r.project_id=p_project
                AND r.managed_for LIKE 'marking-clearance:'||p_key::text||':%'
                AND r.kind='grant' AND r.definition->'clearances'=jsonb_build_array(p_key)
                AND r.definition->'scopes'='[]'::jsonb) THEN 'grant' END
    FROM public.access_work w WHERE w.id=p_work AND w.project_id=p_project
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_work_scope(uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.marking_work_metadata(p_project uuid,p_key uuid,p_work uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',w.id,'kind',w.kind,'rule_id',w.rule_id,'status',w.status,
        'processed',w.processed,'total',w.total,'created_at',w.created_at,'finished_at',w.finished_at,
        'cursor',CASE WHEN w.kind='input_approve' THEN 'Checking removal approvals' ELSE 'Applying clearance' END,
        'error',CASE WHEN w.error IS NOT NULL THEN 'Application failed. Review the current source and authority before retrying.' END,
        'result',CASE WHEN w.status='succeeded' THEN jsonb_build_object('completed',true) END)
    FROM public.access_work w WHERE w.id=p_work AND w.project_id=p_project
        AND lodge_private.marking_work_scope(p_project,p_key,w.id) IS NOT NULL
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_work_metadata(uuid,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.operate_marking_work(p_project uuid,p_key uuid,p_actor uuid,p_action text,p_args jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE identifier uuid:=(p_args->>'work_id')::uuid; needed text; job public.access_work%ROWTYPE;
    saved lodge_private.sealed_requirements%ROWTYPE; people integer; changed boolean:=false;
    page_size integer:=coalesce((p_args->>'limit')::integer,100); start_at integer:=coalesce((p_args->>'offset')::integer,0);
    items jsonb; total bigint;
BEGIN
    IF p_action='jobs' THEN
        IF page_size NOT BETWEEN 1 AND 100 OR start_at<0 THEN RAISE EXCEPTION 'Invalid job page' USING ERRCODE='22023'; END IF;
        SELECT count(*) INTO total FROM public.access_work w WHERE w.project_id=p_project
            AND lodge_private.key_action_authorized(p_project,p_key,p_actor,lodge_private.marking_work_scope(p_project,p_key,w.id));
        SELECT coalesce(jsonb_agg(lodge_private.marking_work_metadata(p_project,p_key,w.id) ORDER BY w.created_at DESC,w.id),'[]'::jsonb)
        INTO items FROM (SELECT w.id,w.created_at FROM public.access_work w WHERE w.project_id=p_project
            AND lodge_private.key_action_authorized(p_project,p_key,p_actor,lodge_private.marking_work_scope(p_project,p_key,w.id))
            ORDER BY w.created_at DESC,w.id LIMIT page_size OFFSET start_at) w;
        RETURN jsonb_build_object('jobs',items,'total',total);
    END IF;
    needed:=lodge_private.marking_work_scope(p_project,p_key,identifier);
    IF needed IS NULL OR NOT lodge_private.key_action_authorized(p_project,p_key,p_actor,needed) THEN
        RAISE EXCEPTION 'This marking job is unavailable' USING ERRCODE='42501';
    END IF;
    IF p_action='job' THEN RETURN lodge_private.marking_work_metadata(p_project,p_key,identifier); END IF;
    -- Content publishers acquire the project fence before the final work lock.
    IF p_action<>'job.cancel' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    END IF;
    SELECT * INTO STRICT job FROM public.access_work WHERE id=identifier FOR UPDATE;
    IF p_action='job.cancel' THEN
        IF job.status IN ('queued','running') THEN
            UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
                finished_at=CASE WHEN status='queued' THEN clock_timestamp() ELSE finished_at END WHERE id=identifier;
            changed:=true;
        END IF;
    ELSIF p_action='job.retry' THEN
        IF job.status IN ('failed','cancelled') THEN
            IF needed='remove' THEN
                SELECT * INTO saved FROM lodge_private.sealed_requirements
                    WHERE id=(job.payload->>'sealed_floor_id')::uuid AND project_id=p_project AND key_id=p_key;
                IF saved.removed_at IS NOT NULL OR saved.removal_work_id IS DISTINCT FROM identifier
                    OR saved.version IS DISTINCT FROM (job.payload->>'version')::bigint
                    OR lodge_private.sealed_requirement_digest(saved.id) IS DISTINCT FROM job.payload->>'evidence_digest' THEN
                    RAISE EXCEPTION 'The source changed. Review its current version.' USING ERRCODE='42501';
                END IF;
                SELECT count(DISTINCT actor_id) INTO people FROM lodge_private.sealed_removal_approvals
                    WHERE floor_id=saved.id AND version=saved.version AND withdrawn_at IS NULL
                        AND evidence_digest=job.payload->>'evidence_digest'
                        AND lodge_private.sealed_remove_authorized(p_project,p_key,actor_id);
                IF people<2 THEN RAISE EXCEPTION 'Two current approvals are required' USING ERRCODE='42501'; END IF;
            END IF;
            UPDATE public.access_work SET status='queued',retry_attempt_base=attempts,error=NULL,lease_until=NULL,
                finished_at=NULL,started_at=NULL,processed=0,total=NULL,cursor=NULL,result=NULL,requested_by=p_actor WHERE id=identifier;
            changed:=true;
        END IF;
    ELSE RAISE EXCEPTION 'Unsupported marking job action' USING ERRCODE='22023'; END IF;
    RETURN jsonb_build_object('changed',changed,'job',lodge_private.marking_work_metadata(p_project,p_key,identifier));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.operate_marking_work(uuid,uuid,uuid,text,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.operate_marking_seal(p_project uuid,p_key uuid,p_actor uuid,p_action text,p_args jsonb,p_receipt jsonb)
RETURNS jsonb LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE floor uuid:=(p_args->>'floor_id')::uuid; approval uuid:=(p_args->>'approval_id')::uuid;
    version bigint:=(p_args->>'expected_version')::bigint; digest text:=p_args->>'expected_digest'; result jsonb;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM lodge_private.sealed_requirements s WHERE s.id=floor AND s.project_id=p_project
        AND s.key_id=p_key AND s.removed_at IS NULL) THEN
        RAISE EXCEPTION 'Sealed marking is unavailable' USING ERRCODE='42501';
    END IF;
    IF p_action='sealed.approve' THEN
        IF NOT lodge_private.key_action_authorized(p_project,p_key,p_actor,'remove') THEN
            RAISE EXCEPTION 'Current removal authority is required' USING ERRCODE='42501';
        END IF;
        PERFORM lodge_private.register_access_authorization(p_receipt||jsonb_build_object(
            'operation','sealed.remove','targets',jsonb_build_array(floor::text||':'||version::text||':'||digest)));
        result:=public.lodge_approve_sealed_removal(p_project,floor,version,digest,p_args->>'reason');
        RETURN result||jsonb_build_object('approvals',(SELECT v->'approvals' FROM lodge_private.scoped_sealed_metadata(p_project,p_key,floor) v));
    ELSIF p_action='sealed.withdraw' THEN
        -- Losing REMOVE cannot prevent a person withdrawing their own consent.
        IF NOT EXISTS(SELECT 1 FROM lodge_private.sealed_removal_approvals a WHERE a.id=approval
            AND a.floor_id=floor AND a.actor_id=p_actor) THEN
            RAISE EXCEPTION 'Your approval is unavailable' USING ERRCODE='42501';
        END IF;
        PERFORM lodge_private.register_access_authorization(p_receipt||jsonb_build_object(
            'operation','sealed.withdraw','targets',jsonb_build_array(approval)));
        RETURN jsonb_build_object('withdrawn',public.lodge_withdraw_sealed_removal(p_project,floor,approval));
    END IF;
    RAISE EXCEPTION 'Unsupported sealed marking action' USING ERRCODE='22023';
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.operate_marking_seal(uuid,uuid,uuid,text,jsonb,jsonb) FROM PUBLIC;
