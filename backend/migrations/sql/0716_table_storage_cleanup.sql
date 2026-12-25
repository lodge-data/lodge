ALTER TABLE public.access_work DROP CONSTRAINT access_work_kind_check;
ALTER TABLE public.access_work ADD CONSTRAINT access_work_kind_check CHECK(kind IN (
    'record','principal','rule_apply','rule_remove','rule_preview','check_access','input_approve','sharing_apply','storage_cleanup','source_propagate'));
CREATE TABLE lodge_private.table_storage_cleanup_items (
    job_id uuid NOT NULL REFERENCES public.access_work(id) ON DELETE CASCADE,
    project_id uuid NOT NULL,
    object_key text NOT NULL,
    outcome text NOT NULL DEFAULT 'pending' CHECK(outcome IN ('pending','retained','deleted')),
    PRIMARY KEY(job_id,object_key),
    FOREIGN KEY(project_id,object_key) REFERENCES lodge_private.table_storage_objects(project_id,object_key)
);
REVOKE ALL ON lodge_private.table_storage_cleanup_items FROM PUBLIC;
CREATE INDEX table_storage_cleanup_queued ON public.access_work(project_id,requested_by,(payload->>'table_id'))
    WHERE kind='storage_cleanup' AND status='queued';

CREATE FUNCTION lodge_private.enqueue_table_storage_cleanup() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE object lodge_private.table_storage_objects%ROWTYPE; job uuid; actor uuid; actor_kind text;
    project_tenant uuid; cleanup_project uuid;
BEGIN
    PERFORM lodge_private.table_storage_lock(OLD.project_id);
    SELECT * INTO object FROM lodge_private.table_storage_objects
        WHERE project_id=OLD.project_id AND object_key=OLD.object_key FOR UPDATE;
    IF object.state='deleted' OR NOT object.cleanup_candidate OR EXISTS(
        SELECT 1 FROM lodge_private.table_storage_references
        WHERE project_id=OLD.project_id AND object_key=OLD.object_key)
        THEN RETURN NULL; END IF;
    cleanup_project:=CASE WHEN EXISTS(SELECT 1 FROM public.projects WHERE id=OLD.project_id)
        THEN OLD.project_id ELSE OLD.consumer_project_id END;
    IF NOT EXISTS(SELECT 1 FROM public.projects WHERE id=cleanup_project) THEN RETURN NULL; END IF;
    actor_kind:=nullif(current_setting('lodge.principal_kind',true),'');
    SELECT tenant_id INTO project_tenant FROM public.projects WHERE id=cleanup_project;
    IF actor_kind IN ('user','service_account') THEN
        actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    ELSE actor_kind:=NULL; END IF;
    SELECT id INTO job FROM public.access_work WHERE project_id=cleanup_project
        AND requested_by IS NOT DISTINCT FROM actor AND principal_kind IS NOT DISTINCT FROM actor_kind
        AND kind='storage_cleanup' AND status='queued'
        AND payload->>'table_id'=object.producer_table_id::text ORDER BY created_at LIMIT 1 FOR UPDATE;
    IF job IS NULL THEN
        job:=gen_random_uuid();
        INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by,principal_kind)
            VALUES(job,project_tenant,cleanup_project,'storage_cleanup',
                jsonb_build_object('table_id',object.producer_table_id,'storage_project_id',object.project_id),actor,actor_kind);
    END IF;
    INSERT INTO lodge_private.table_storage_cleanup_items(job_id,project_id,object_key)
        VALUES(job,object.project_id,object.object_key) ON CONFLICT DO NOTHING;
    RETURN NULL;
END
$fn$;
-- Evaluate the final references at COMMIT, after a rewrite has added its new
-- references and after cascading source removals have completed.
CREATE CONSTRAINT TRIGGER lodge_table_storage_cleanup AFTER DELETE ON lodge_private.table_storage_references
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION lodge_private.enqueue_table_storage_cleanup();

CREATE FUNCTION lodge_read_table_storage_cleanup(p_project uuid,p_job uuid DEFAULT NULL,
    p_limit integer DEFAULT 25,p_offset integer DEFAULT 0) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE result jsonb;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'library.cleanup.read',p_project::text)
        OR p_limit NOT BETWEEN 1 AND 100 OR p_offset<0 THEN
        RAISE EXCEPTION 'Current cleanup read admission required' USING ERRCODE='42501';
    END IF;
    WITH owned AS MATERIALIZED (
        SELECT w.id,w.project_id,w.payload->>'table_id' AS table_id,w.kind,w.status,w.processed AS completed,
            w.total,w.error,w.created_at,w.finished_at,w.status='cancelling' AS cancel_requested,
            CASE WHEN w.status='queued' THEN 'Waiting for a worker' WHEN w.status='running' THEN 'Removing unused table storage'
                 WHEN w.status='succeeded' THEN 'Storage checked' WHEN w.status IN ('cancelling','cancelled') THEN 'Cleanup cancelled'
                 ELSE 'Cleanup failed' END AS phase
        FROM public.access_work w WHERE w.project_id=p_project AND w.kind='storage_cleanup'
            AND w.requested_by::text=current_setting('lodge.principal_id',true)
            AND w.principal_kind=current_setting('lodge.principal_kind',true)
            AND (p_job IS NULL OR w.id=p_job)
    ), page AS (SELECT * FROM owned ORDER BY created_at DESC,id DESC LIMIT p_limit OFFSET p_offset)
    SELECT jsonb_build_object('jobs',coalesce((SELECT jsonb_agg(to_jsonb(page)) FROM page),'[]'::jsonb),
        'total',(SELECT count(*) FROM owned)) INTO result;
    RETURN result;
END
$fn$;

CREATE FUNCTION lodge_authorize_table_cleanup(p_payload text,p_signature text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt jsonb;
BEGIN
    receipt:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:table-cleanup');
    IF coalesce(receipt->>'operation','') NOT IN ('library.cleanup.read','library.cleanup.cancel','library.cleanup.retry')
        OR coalesce(receipt->>'principal_kind','') NOT IN ('user','service_account') THEN
        RAISE EXCEPTION 'Exact cleanup admission required' USING ERRCODE='42501';
    END IF;
    PERFORM lodge_private.register_access_authorization(receipt,receipt->>'principal_kind');
END
$fn$;

CREATE FUNCTION lodge_private.project_table_cleanup_job(p_payload text,p_signature text,p_finishing boolean)
RETURNS public.project_deletions LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt jsonb; job public.project_deletions%ROWTYPE;
BEGIN
    receipt:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:project-table-cleanup');
    SELECT * INTO job FROM public.project_deletions WHERE id=(receipt->>'job')::uuid;
    IF job.id IS NULL OR job.status<>'running' OR job.records_deleted IS DISTINCT FROM p_finishing OR job.cancel_requested
        OR job.lease_token IS NULL OR job.lease_expires_at IS NULL
        OR job.lease_token IS DISTINCT FROM (receipt->>'lease')::uuid
        OR job.lease_expires_at<=statement_timestamp()
        OR receipt->>'project' IS DISTINCT FROM job.target_project_id::text
        OR receipt->>'tenant' IS DISTINCT FROM job.tenant_id::text
        OR receipt->>'actor' IS DISTINCT FROM job.requested_by::text
        OR receipt->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR receipt->>'operation' IS DISTINCT FROM (CASE WHEN p_finishing THEN 'finish' ELSE 'claim' END)
        OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
        OR current_setting('lodge.principal_id',true) IS DISTINCT FROM job.requested_by::text
        OR (nullif(current_setting('lodge.tenant_id',true),'') IS NOT NULL AND job.tenant_id IS NOT NULL
            AND job.tenant_id IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')::uuid)
        OR (NOT p_finishing AND NOT EXISTS(SELECT 1 FROM public.users u WHERE u.id=job.requested_by AND u.is_active
            AND (u.tenant_id IS NOT DISTINCT FROM job.tenant_id OR u.is_admin)))
        OR EXISTS(SELECT 1 FROM public.projects WHERE id=job.target_project_id) THEN
        RAISE EXCEPTION 'Current project deletion lease and final-reference admission required' USING ERRCODE='42501';
    END IF;
    RETURN job;
END
$fn$;

CREATE FUNCTION lodge_claim_project_table_storage(p_payload text,p_signature text,p_keys text[])
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt jsonb; job public.project_deletions%ROWTYPE; item record; domain uuid;
    claimed jsonb:='[]'::jsonb; retained jsonb:='[]'::jsonb; spec jsonb;
BEGIN
    job:=lodge_private.project_table_cleanup_job(p_payload,p_signature,false);
    receipt:=p_payload::jsonb;
    IF receipt->>'keys_digest' IS DISTINCT FROM encode(public.digest(to_jsonb(p_keys)::text,'sha256'),'hex') THEN
        RAISE EXCEPTION 'Exact project cleanup key set required' USING ERRCODE='42501';
    END IF;
    FOR domain IN SELECT job.target_project_id UNION
        SELECT project_id FROM lodge_private.table_storage_objects WHERE cleanup_candidate
            AND cleanup_project_id=job.target_project_id AND tenant_id IS NOT DISTINCT FROM job.tenant_id UNION
        SELECT DISTINCT o.project_id FROM unnest(p_keys) candidate(key)
        JOIN lodge_private.table_storage_objects o ON o.object_key=candidate.key
            AND o.project_id=(CASE WHEN candidate.key ~ '^datatables/[0-9a-f-]{36}/'
                THEN split_part(candidate.key,'/',2)::uuid END)
        WHERE o.tenant_id IS NOT DISTINCT FROM job.tenant_id ORDER BY 1
    LOOP
        PERFORM lodge_private.table_storage_lock(domain);
    END LOOP;
    FOR item IN WITH wanted AS (
        SELECT project_id,object_key FROM lodge_private.table_storage_objects WHERE project_id=job.target_project_id
            OR (cleanup_candidate AND cleanup_project_id=job.target_project_id AND tenant_id IS NOT DISTINCT FROM job.tenant_id)
        UNION SELECT o.project_id,o.object_key FROM unnest(p_keys) candidate(key)
        JOIN lodge_private.table_storage_objects o ON o.object_key=candidate.key
            AND o.project_id=(CASE WHEN candidate.key ~ '^datatables/[0-9a-f-]{36}/'
                THEN split_part(candidate.key,'/',2)::uuid END)
        WHERE o.tenant_id IS NOT DISTINCT FROM job.tenant_id
    ) SELECT o.* FROM lodge_private.table_storage_objects o JOIN wanted USING(project_id,object_key)
        WHERE o.state<>'deleted' ORDER BY o.project_id,o.object_key FOR UPDATE OF o
    LOOP
        spec:=jsonb_build_object('key',item.object_key,'storage_kind',item.storage_kind,
            'id',item.producer_table_id,'project_id',item.project_id,'tenant_id',item.tenant_id);
        IF (item.project_id<>job.target_project_id AND EXISTS(SELECT 1 FROM public.projects WHERE id=item.project_id)) OR EXISTS(
            SELECT 1 FROM lodge_private.table_storage_references r
            WHERE r.project_id=item.project_id AND r.object_key=item.object_key) THEN
            retained:=retained||jsonb_build_array(spec);
        ELSE
            UPDATE lodge_private.table_storage_objects SET state='deleting',
                deletion_started_at=coalesce(deletion_started_at,now())
                WHERE project_id=item.project_id AND object_key=item.object_key;
            claimed:=claimed||jsonb_build_array(spec);
        END IF;
    END LOOP;
    RETURN jsonb_build_object('claimed',claimed,'retained',retained);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_claim_project_table_storage(text,text,text[]) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_claim_project_table_storage(text,text,text[]) TO lodge_app;
END IF; END $grant$;

CREATE FUNCTION lodge_finish_project_table_storage(p_payload text,p_signature text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job public.project_deletions%ROWTYPE; item jsonb; domain uuid;
BEGIN
    job:=lodge_private.project_table_cleanup_job(p_payload,p_signature,true);
    IF job.files_completed<jsonb_array_length(coalesce(job.storage_manifest->'keys','[]'::jsonb))
        +jsonb_array_length(coalesce(job.storage_manifest->'table_objects','[]'::jsonb))
        OR job.tables_completed<jsonb_array_length(coalesce(job.storage_manifest->'tables','[]'::jsonb)) THEN
        RAISE EXCEPTION 'All admitted project storage must finish before completion' USING ERRCODE='42501';
    END IF;
    FOR domain IN SELECT DISTINCT (value->>'project_id')::uuid FROM jsonb_array_elements(
        coalesce(job.storage_manifest->'table_objects','[]'::jsonb)||
        coalesce(job.storage_manifest->'tables','[]'::jsonb)) WHERE value ? 'key' ORDER BY 1
    LOOP PERFORM lodge_private.table_storage_lock(domain); END LOOP;
    FOR item IN SELECT value FROM jsonb_array_elements(
        coalesce(job.storage_manifest->'table_objects','[]'::jsonb)||
        coalesce(job.storage_manifest->'tables','[]'::jsonb)) WHERE value ? 'key'
    LOOP
        IF (item->>'project_id' IS DISTINCT FROM job.target_project_id::text AND EXISTS(
            SELECT 1 FROM public.projects WHERE id=(item->>'project_id')::uuid)) OR EXISTS(
            SELECT 1 FROM lodge_private.table_storage_references WHERE project_id=(item->>'project_id')::uuid
                AND object_key=item->>'key') THEN
            RAISE EXCEPTION 'Project storage completion does not match its admitted objects' USING ERRCODE='42501';
        END IF;
        UPDATE lodge_private.table_storage_objects SET state='deleted',deleted_at=now()
            WHERE project_id=(item->>'project_id')::uuid AND object_key=item->>'key' AND state='deleting';
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_finish_project_table_storage(text,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_finish_project_table_storage(text,text) TO lodge_app;
END IF; END $grant$;

CREATE FUNCTION lodge_command_table_storage_cleanup(p_project uuid,p_job uuid,p_command text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF p_command NOT IN ('cancel','retry') OR NOT public.lodge_access_admin_write_allowed(
        p_project,'library.cleanup.'||p_command,p_job::text) THEN
        RAISE EXCEPTION 'Exact cleanup command admission required' USING ERRCODE='42501';
    END IF;
    IF p_command='cancel' THEN
        UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
            finished_at=CASE WHEN status='queued' THEN now() ELSE NULL END
            WHERE id=p_job AND project_id=p_project AND kind='storage_cleanup' AND status IN ('queued','running')
                AND requested_by::text=current_setting('lodge.principal_id',true)
                AND principal_kind=current_setting('lodge.principal_kind',true);
    ELSE
        UPDATE public.access_work SET status='queued',retry_attempt_base=attempts,error=NULL,lease_until=NULL,finished_at=NULL,
            started_at=NULL,processed=0,total=NULL,cursor=NULL,result=NULL
            WHERE id=p_job AND project_id=p_project AND kind='storage_cleanup' AND status IN ('failed','cancelled')
                AND requested_by::text=current_setting('lodge.principal_id',true)
                AND principal_kind=current_setting('lodge.principal_kind',true);
    END IF;
    RETURN FOUND;
END
$fn$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_read_table_storage_cleanup(uuid,uuid,integer,integer),
    lodge_command_table_storage_cleanup(uuid,uuid,text),lodge_authorize_table_cleanup(text,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_read_table_storage_cleanup(uuid,uuid,integer,integer),
        lodge_command_table_storage_cleanup(uuid,uuid,text),lodge_authorize_table_cleanup(text,text) TO lodge_app;
END IF; END $grant$;
