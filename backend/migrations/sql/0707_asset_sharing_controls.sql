CREATE FUNCTION lodge_asset_sharing_options(p_project uuid,p_kind text,p_asset uuid,p_principal_kind text,
    p_query text,p_limit integer,p_offset integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE relation text; label text; condition text; tenant uuid; result jsonb;
BEGIN
    PERFORM lodge_private.sharing_admit(p_project,p_kind,p_asset,'sharing.read',p_kind||':'||p_asset::text);
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 OR p_offset IS NULL OR p_offset<0
      OR p_query IS NULL OR length(p_query)>200 THEN
        RAISE EXCEPTION 'Invalid recipient page' USING ERRCODE='23514';
    END IF;
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    CASE p_principal_kind
      WHEN 'user' THEN relation:='users'; label:='coalesce(nullif(display_name,''''),email)';
        condition:='is_active AND (tenant_id IS NOT DISTINCT FROM $1 OR (tenant_id IS NULL AND is_admin))';
      WHEN 'group' THEN relation:='groups'; label:='name'; condition:='tenant_id IS NOT DISTINCT FROM $1';
      WHEN 'role' THEN relation:='role_definitions'; label:='name';
        condition:='(tenant_id IS NULL OR tenant_id IS NOT DISTINCT FROM $1) AND (project_id IS NULL OR project_id=$2)';
      WHEN 'service_account' THEN relation:='service_accounts'; label:='name';
        condition:='tenant_id IS NOT DISTINCT FROM $1 AND deactivated_at IS NULL';
      WHEN 'guest' THEN relation:='guests'; label:='coalesce(nullif(display_name,''''),email)';
        condition:='tenant_id IS NOT DISTINCT FROM $1 AND status=''active''';
      ELSE RAISE EXCEPTION 'Unsupported recipient kind' USING ERRCODE='23514';
    END CASE;
    IF to_regclass('public.'||relation) IS NULL THEN
        RETURN jsonb_build_object('options','[]'::jsonb,'total',0);
    END IF;
    EXECUTE format('WITH found AS (SELECT id,%s AS label FROM public.%I WHERE %s AND %s ILIKE $3), '
        'page AS (SELECT * FROM found ORDER BY label,id LIMIT $4 OFFSET $5) '
        'SELECT jsonb_build_object(''options'',coalesce((SELECT jsonb_agg(jsonb_build_object('
        '''principal_kind'',$6,''principal_id'',id,''label'',label) ORDER BY label,id) FROM page),''[]''::jsonb),'
        '''total'',(SELECT count(*) FROM found))',label,relation,condition,label)
      INTO result USING tenant,p_project,'%'||p_query||'%',p_limit,p_offset,p_principal_kind;
    RETURN result;
END
$fn$;

CREATE FUNCTION lodge_asset_sharing_jobs(p_project uuid,p_kind text,p_asset uuid,p_work uuid,
    p_limit integer DEFAULT 25,p_offset integer DEFAULT 0) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source uuid; result jsonb;
BEGIN
    PERFORM lodge_private.sharing_admit(p_project,p_kind,p_asset,'sharing.jobs.read',p_kind||':'||p_asset::text,false);
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100 OR p_offset IS NULL OR p_offset<0 THEN
        RAISE EXCEPTION 'Invalid sharing job page' USING ERRCODE='23514';
    END IF;
    SELECT source_id INTO source FROM lodge_private.sharing_source(p_project,p_kind,p_asset);
    WITH found AS (SELECT w.id,w.kind,w.status,w.processed,w.total,w.cursor,w.error,w.result,w.created_at,w.finished_at
        FROM public.access_work w WHERE w.project_id=p_project AND w.kind='sharing_apply'
          AND w.payload->>'sharing_source'=source::text AND (p_work IS NULL OR w.id=p_work)),
    page AS (SELECT * FROM found ORDER BY created_at DESC,id DESC LIMIT p_limit OFFSET p_offset)
    SELECT jsonb_build_object('jobs',coalesce((SELECT jsonb_agg(to_jsonb(page) ORDER BY created_at DESC,id DESC)
        FROM page),'[]'::jsonb),'total',(SELECT count(*) FROM found)) INTO result;
    RETURN result;
END
$fn$;

CREATE FUNCTION lodge_control_asset_sharing_job(p_project uuid,p_kind text,p_asset uuid,p_work uuid,p_action text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source uuid; changed uuid;
BEGIN
    IF p_action NOT IN ('cancel','retry') THEN
        RAISE EXCEPTION 'Unsupported sharing job action' USING ERRCODE='23514';
    END IF;
    PERFORM lodge_private.sharing_admit(p_project,p_kind,p_asset,'sharing.jobs.'||p_action,
        p_kind||':'||p_asset::text||':'||p_work::text,false);
    SELECT source_id INTO source FROM lodge_private.sharing_source(p_project,p_kind,p_asset);
    IF p_action='cancel' THEN
        UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
            finished_at=CASE WHEN status='queued' THEN now() ELSE NULL END
        WHERE id=p_work AND project_id=p_project AND kind='sharing_apply'
            AND payload->>'sharing_source'=source::text AND status IN ('queued','running') RETURNING id INTO changed;
    ELSE
        UPDATE public.access_work SET status='queued',retry_attempt_base=attempts,error=NULL,
            lease_until=NULL,finished_at=NULL,started_at=NULL,processed=0,total=NULL,cursor=NULL,result=NULL
        WHERE id=p_work AND project_id=p_project AND kind='sharing_apply' AND status IN ('failed','cancelled')
            AND payload->>'sharing_source'=source::text
            AND payload->>'sharing_revision'=lodge_private.sharing_revision(p_project,p_kind,p_asset)
        RETURNING id INTO changed;
    END IF;
    RETURN changed IS NOT NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_asset_sharing_options(uuid,text,uuid,text,text,integer,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_asset_sharing_jobs(uuid,text,uuid,uuid,integer,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_control_asset_sharing_job(uuid,text,uuid,uuid,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_asset_sharing(uuid,text,uuid),
      lodge_update_asset_sharing(uuid,text,uuid,text,boolean,jsonb),
      lodge_asset_sharing_options(uuid,text,uuid,text,text,integer,integer),
      lodge_asset_sharing_jobs(uuid,text,uuid,uuid,integer,integer),
      lodge_control_asset_sharing_job(uuid,text,uuid,uuid,text) TO lodge_app;
END IF; END $grant$;
