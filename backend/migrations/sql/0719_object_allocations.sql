-- The existing object/reference ledger also records outputs before external I/O.
-- An allocation is owned by a live SQL transaction, not by a pathname alone.
CREATE FUNCTION lodge_private.table_copy_system_role() RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $fn$
    SELECT coalesce((SELECT rolsuper OR rolbypassrls OR oid=(SELECT relowner FROM pg_class WHERE oid='public.data_tables'::regclass)
        FROM pg_roles WHERE rolname=coalesce(nullif(current_setting('role',true),'none'),session_user)),false)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.table_copy_system_role() FROM PUBLIC;
CREATE FUNCTION lodge_private.object_allocation_owner_active(p_transaction xid8) RETURNS boolean
LANGUAGE plpgsql VOLATILE SET search_path=pg_catalog,pg_temp AS $fn$
BEGIN
    RETURN coalesce(pg_xact_status(p_transaction)='in progress',false);
EXCEPTION WHEN invalid_parameter_value THEN
    -- A future or no-longer-trackable full XID never establishes liveness.
    RETURN false;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.object_allocation_owner_active(xid8) FROM PUBLIC;
ALTER TABLE lodge_private.table_storage_objects ADD COLUMN allocation_id uuid;
ALTER TABLE lodge_private.table_storage_objects ADD COLUMN allocation_transaction xid8;
ALTER TABLE lodge_private.table_storage_objects DROP CONSTRAINT table_storage_objects_storage_kind_check;
ALTER TABLE lodge_private.table_storage_objects ADD CONSTRAINT table_storage_objects_storage_kind_check
    CHECK(storage_kind IN ('parquet','iceberg_catalog','iceberg_file'));
CREATE INDEX table_storage_allocations ON lodge_private.table_storage_objects(allocation_id)
    WHERE allocation_id IS NOT NULL;

CREATE FUNCTION lodge_register_object_allocations(p_payload text,p_signature text,p_objects text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; project uuid; allocation uuid; target uuid; tenant uuid; actor uuid;
    owner_xid xid8; job public.access_work%ROWTYPE; item jsonb; existing lodge_private.table_storage_objects%ROWTYPE;
    expected_namespace text; allocated_key text;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:object-allocations');
    project:=(claim->>'project')::uuid; allocation:=(claim->>'allocation')::uuid;
    target:=(claim->>'target')::uuid; tenant:=(claim->>'tenant')::uuid;
    actor:=(claim->>'actor')::uuid; owner_xid:=(claim->>'owner_transaction')::xid8;
    IF claim->>'objects_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_objects,'UTF8'),'sha256'),'hex')
        OR claim->>'actor' IS DISTINCT FROM nullif(current_setting('lodge.principal_id',true),'')
        OR claim->>'principal_kind' IS DISTINCT FROM nullif(current_setting('lodge.principal_kind',true),'')
        OR (claim->>'principal_kind' IS NOT NULL AND (
            claim->>'tenant' IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
            OR NOT lodge_private.transfer_principal_current(project)))
        OR (claim->>'principal_kind' IS NULL AND NOT lodge_private.table_copy_system_role())
        OR NOT EXISTS(SELECT 1 FROM pg_locks WHERE pid=(claim->>'owner_backend')::int
            AND locktype='transactionid' AND mode='ExclusiveLock' AND granted
            AND transactionid::text=((owner_xid::text::bigint % 4294967296)::text))
        OR owner_xid>=pg_current_xact_id() OR pg_visible_in_snapshot(owner_xid,pg_current_snapshot())
        OR pg_try_advisory_xact_lock(hashtextextended(allocation::text,7191))
        OR jsonb_typeof(p_objects::jsonb) IS DISTINCT FROM 'array'
        OR jsonb_array_length(p_objects::jsonb)>4096 THEN
        RAISE EXCEPTION 'Live exact output allocation required' USING ERRCODE='42501';
    END IF;
    -- Fail promptly if deletion already owns the project row; never wait for
    -- a deleter that might itself be waiting for the publisher's project lock.
    PERFORM id FROM public.projects WHERE id=project AND tenant_id IS NOT DISTINCT FROM tenant
        FOR KEY SHARE NOWAIT;
    IF NOT FOUND THEN RAISE EXCEPTION 'Output project unavailable' USING ERRCODE='42501'; END IF;
    SELECT * INTO job FROM public.access_work WHERE id=allocation FOR UPDATE NOWAIT;
    IF job.id IS NULL THEN
        IF EXISTS(SELECT 1 FROM public.data_tables WHERE id=target) THEN
            RAISE EXCEPTION 'Fresh output owner required' USING ERRCODE='42501';
        END IF;
        INSERT INTO public.access_work(id,tenant_id,project_id,kind,status,payload,requested_by,
            principal_kind,lease_until,total)
        VALUES(allocation,tenant,project,'storage_cleanup','running',jsonb_build_object(
            'allocation_id',allocation,'table_id',target,'storage_project_id',project,
            'owner_transaction',owner_xid::text,'owner_backend',(claim->>'owner_backend')::int),
            actor,claim->>'principal_kind',now()+interval '5 minutes',0);
    ELSIF job.kind<>'storage_cleanup' OR job.project_id IS DISTINCT FROM project
        OR job.tenant_id IS DISTINCT FROM tenant OR job.requested_by IS DISTINCT FROM actor
        OR job.principal_kind IS DISTINCT FROM claim->>'principal_kind'
        OR job.payload->>'table_id' IS DISTINCT FROM target::text
        OR job.payload->>'owner_transaction' IS DISTINCT FROM owner_xid::text
        OR job.payload->>'owner_backend' IS DISTINCT FROM claim->>'owner_backend'
        OR job.status NOT IN ('running','queued') THEN
        RAISE EXCEPTION 'Output allocation identity changed' USING ERRCODE='42501';
    END IF;
    expected_namespace:=CASE WHEN tenant IS NULL THEN '' ELSE 't_'||replace(tenant::text,'-','')||'__' END
        ||'p_'||replace(project::text,'-','');
    FOR item IN SELECT value FROM jsonb_array_elements(p_objects::jsonb) LOOP
        allocated_key:=item->>'key';
        IF item->>'storage_kind'='parquet' THEN
            IF allocated_key !~ ('^datatables/'||project::text||'/'||target::text||'/transactions/[^/]+\.parquet$') THEN
                RAISE EXCEPTION 'Output key is outside its exact owner' USING ERRCODE='42501'; END IF;
        ELSIF item->>'storage_kind'='iceberg_file' THEN
            IF allocated_key !~ '^(file|s3|abfs|abfss)://' OR position(
                '/'||expected_namespace||'/dt_'||replace(target::text,'-','')||'/' IN allocated_key)=0
                OR allocated_key ~ '(^|/)\.\.(/|$)' THEN
                RAISE EXCEPTION 'Warehouse output is outside its exact owner' USING ERRCODE='42501'; END IF;
        ELSE RAISE EXCEPTION 'Known output storage kind required' USING ERRCODE='42501'; END IF;
        IF allocated_key IS NULL OR EXISTS(SELECT 1 FROM lodge_private.table_storage_objects o
            WHERE o.object_key=allocated_key
                AND (o.project_id<>project OR o.tenant_id IS DISTINCT FROM tenant)) THEN
            RAISE EXCEPTION 'Output storage already belongs to another domain' USING ERRCODE='42501';
        END IF;
        INSERT INTO lodge_private.table_storage_objects(project_id,tenant_id,object_key,producer_table_id,
            storage_kind,cleanup_candidate,cleanup_project_id,allocation_id,allocation_transaction)
        VALUES(project,tenant,allocated_key,target,item->>'storage_kind',true,project,allocation,owner_xid)
        ON CONFLICT DO NOTHING;
        SELECT * INTO existing FROM lodge_private.table_storage_objects o
            WHERE o.project_id=project AND o.object_key=allocated_key FOR UPDATE NOWAIT;
        IF existing.allocation_id IS DISTINCT FROM allocation OR existing.allocation_transaction IS DISTINCT FROM owner_xid
            OR existing.producer_table_id<>target OR existing.storage_kind IS DISTINCT FROM item->>'storage_kind'
            OR existing.state<>'active' THEN
            RAISE EXCEPTION 'Existing object cannot become a new allocation' USING ERRCODE='42501';
        END IF;
        INSERT INTO lodge_private.table_storage_cleanup_items(job_id,project_id,object_key)
            VALUES(allocation,project,allocated_key) ON CONFLICT DO NOTHING;
    END LOOP;
    UPDATE public.access_work SET total=(SELECT count(*) FROM lodge_private.table_storage_cleanup_items
        WHERE job_id=allocation),lease_until=CASE WHEN attempts=0 THEN now()+interval '5 minutes' ELSE lease_until END
        WHERE id=allocation;
END
$fn$;

CREATE FUNCTION lodge_settle_object_allocations(p_payload text,p_signature text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; job public.access_work%ROWTYPE; allocation uuid; missing boolean;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:settle-object-allocations');
    allocation:=(claim->>'allocation')::uuid;
    SELECT * INTO job FROM public.access_work WHERE id=allocation FOR UPDATE NOWAIT;
    IF job.id IS NULL THEN RETURN; END IF;
    IF job.kind<>'storage_cleanup' OR job.payload->>'allocation_id' IS DISTINCT FROM allocation::text
        OR job.payload->>'owner_transaction' IS DISTINCT FROM claim->>'owner_transaction'
        OR job.payload->>'owner_backend' IS DISTINCT FROM claim->>'owner_backend'
        OR job.requested_by::text IS DISTINCT FROM claim->>'actor'
        OR job.principal_kind IS DISTINCT FROM claim->>'principal_kind'
        OR job.project_id::text IS DISTINCT FROM claim->>'project'
        OR job.tenant_id::text IS DISTINCT FROM claim->>'tenant' THEN
        RAISE EXCEPTION 'Exact allocation settlement required' USING ERRCODE='42501';
    END IF;
    IF claim->>'committed'='true' THEN
        SELECT EXISTS(SELECT 1 FROM lodge_private.table_storage_objects o WHERE o.allocation_id=allocation
            AND NOT EXISTS(SELECT 1 FROM lodge_private.table_storage_references r
                WHERE r.project_id=o.project_id AND r.object_key=o.object_key)) INTO missing;
        IF missing THEN RAISE EXCEPTION 'Committed output reference ownership required' USING ERRCODE='55000'; END IF;
        UPDATE public.access_work SET status='succeeded',processed=total,finished_at=now(),lease_until=NULL,
            result=jsonb_build_object('retained',total,'deleted',0) WHERE id=allocation AND attempts=0
                AND status IN ('running','queued');
    ELSE
        UPDATE public.access_work SET status='queued',lease_until=NULL
            WHERE id=allocation AND attempts=0 AND status IN ('running','queued');
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_register_object_allocations(text,text,text),
    lodge_settle_object_allocations(text,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_register_object_allocations(text,text,text),
        lodge_settle_object_allocations(text,text) TO lodge_app;
END IF; END $grant$;
