-- The runtime may inspect its own transfers. Only signed admission/cancel
-- functions and the isolated system worker may change the durable ledger.

-- A copied folder retains its source's effective requirement independently of
-- later source/ancestor declassification through asset_folders.retained_access_tuple_id
-- (0730), which lodge_private.folder_tuple combines along the path.

CREATE TABLE library_transfers (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    principal_kind text NOT NULL CHECK(principal_kind IN ('user','service_account')),
    principal_id text NOT NULL,
    request jsonb NOT NULL CHECK(jsonb_typeof(request)='object'),
    state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','succeeded','failed','cancelled')),
    cancel_requested boolean NOT NULL DEFAULT false,
    completed bigint NOT NULL DEFAULT 0 CHECK(completed>=0),
    total bigint NOT NULL DEFAULT 0 CHECK(total>=0),
    current_label text,
    message text,
    error text,
    results_count bigint NOT NULL DEFAULT 0 CHECK(results_count>=0),
    plan_ready boolean NOT NULL DEFAULT false,
    archive_key text,
    filename text,
    lease_token uuid,
    lease_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);
CREATE INDEX library_transfers_owner ON library_transfers(project_id,principal_kind,principal_id,created_at DESC);
CREATE INDEX library_transfers_pending ON library_transfers(state,lease_until) WHERE state IN ('queued','running');
ALTER TABLE library_transfers ENABLE ROW LEVEL SECURITY;
CREATE POLICY library_transfer_owner ON library_transfers FOR SELECT USING (
    principal_kind=current_setting('lodge.principal_kind',true)
    AND principal_id=current_setting('lodge.principal_id',true)
    AND (nullif(current_setting('lodge.tenant_id',true),'') IS NULL
         OR tenant_id IS NULL OR tenant_id=nullif(current_setting('lodge.tenant_id',true),'')::uuid)
);
CREATE POLICY library_transfer_no_insert ON library_transfers AS RESTRICTIVE FOR INSERT WITH CHECK(false);
CREATE POLICY library_transfer_no_update ON library_transfers AS RESTRICTIVE FOR UPDATE USING(false) WITH CHECK(false);
CREATE POLICY library_transfer_no_delete ON library_transfers AS RESTRICTIVE FOR DELETE USING(false);

-- Page large plans/results without rewriting a growing document per item.
CREATE TABLE library_transfer_entries (
    job_id uuid NOT NULL REFERENCES library_transfers(id) ON DELETE CASCADE,
    ordinal bigint NOT NULL CHECK(ordinal>=0),
    source_type text NOT NULL,
    source_id uuid NOT NULL,
    parent_type text,
    parent_id uuid,
    name text NOT NULL,
    relative_path text NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','copied','exported')),
    target jsonb,
    evidence jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(evidence)='object'),
    PRIMARY KEY(job_id,ordinal),
    UNIQUE(job_id,source_type,source_id)
);
CREATE INDEX library_transfer_results ON library_transfer_entries(job_id,ordinal) WHERE target IS NOT NULL;
ALTER TABLE library_transfer_entries ENABLE ROW LEVEL SECURITY;
-- Names and paths are historical content. Runtime SQL cannot read this private
-- plan after source access is withdrawn. Signed reads expose opaque references
-- and evidence only; actual content is always re-read through ordinary RLS.
CREATE POLICY library_transfer_entry_no_read ON library_transfer_entries FOR SELECT USING(false);
CREATE POLICY library_transfer_entry_no_insert ON library_transfer_entries AS RESTRICTIVE FOR INSERT WITH CHECK(false);
CREATE POLICY library_transfer_entry_no_update ON library_transfer_entries AS RESTRICTIVE FOR UPDATE USING(false) WITH CHECK(false);
CREATE POLICY library_transfer_entry_no_delete ON library_transfer_entries AS RESTRICTIVE FOR DELETE USING(false);

CREATE FUNCTION public.lodge_library_transfer_create(p_project uuid,p_id uuid,p_request jsonb)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE owner_kind text := current_setting('lodge.principal_kind',true);
        owner_id text := current_setting('lodge.principal_id',true);
        tenant uuid;
BEGIN
    PERFORM lodge_private.assert_library_caller(p_project,'library.transfer.create',jsonb_build_array(p_project,p_id,p_request));
    IF owner_kind NOT IN ('user','service_account') OR coalesce(owner_id,'')=''
       OR coalesce(p_request->>'operation','') NOT IN ('copy','download')
       OR jsonb_typeof(p_request->'items') IS DISTINCT FROM 'array'
       OR jsonb_array_length(p_request->'items') NOT BETWEEN 1 AND 5000
       OR jsonb_typeof(p_request->'binding') IS DISTINCT FROM 'object'
       OR p_request->'binding'->'user'->>'principal_kind' IS DISTINCT FROM owner_kind
       OR p_request->'binding'->'user'->>'user_id' IS DISTINCT FROM owner_id THEN
        RAISE EXCEPTION 'Invalid Library transfer' USING ERRCODE='22023';
    END IF;
    SELECT tenant_id INTO STRICT tenant FROM projects WHERE id=p_project;
    INSERT INTO library_transfers(id,tenant_id,project_id,principal_kind,principal_id,request,total)
    VALUES(p_id,tenant,p_project,owner_kind,owner_id,p_request,jsonb_array_length(p_request->'items'));
    RETURN p_id;
END
$fn$;

CREATE FUNCTION public.lodge_library_transfer_cancel(p_project uuid,p_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(p_project,'library.transfer.cancel',jsonb_build_array(p_project,p_id));
    UPDATE library_transfers SET cancel_requested=true,updated_at=now(),
      state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
      finished_at=CASE WHEN state='queued' THEN now() ELSE finished_at END
    WHERE id=p_id AND project_id=p_project
      AND principal_kind=current_setting('lodge.principal_kind',true)
      AND principal_id=current_setting('lodge.principal_id',true)
      AND state IN ('queued','running');
    IF NOT FOUND AND NOT EXISTS(SELECT 1 FROM library_transfers WHERE id=p_id AND project_id=p_project
       AND principal_kind=current_setting('lodge.principal_kind',true)
       AND principal_id=current_setting('lodge.principal_id',true)) THEN
        RAISE EXCEPTION 'Transfer not found' USING ERRCODE='42704';
    END IF;
END
$fn$;

CREATE FUNCTION public.lodge_library_transfer_dispatch_failed(p_project uuid,p_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(p_project,'library.transfer.dispatch_failed',jsonb_build_array(p_project,p_id));
    UPDATE library_transfers SET state='failed',error='The worker queue is unavailable. Start the transfer again.',updated_at=now(),finished_at=now()
    WHERE id=p_id AND project_id=p_project AND state='queued'
      AND principal_kind=current_setting('lodge.principal_kind',true)
      AND principal_id=current_setting('lodge.principal_id',true);
END
$fn$;

CREATE FUNCTION public.lodge_library_transfer_entries(p_project uuid,p_job uuid,p_mode text,p_offset bigint,p_limit integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE output jsonb;
BEGIN
    PERFORM lodge_private.assert_library_caller(p_project,'library.transfer.read',jsonb_build_array(p_project,p_job,p_mode,p_offset,p_limit));
    IF p_mode NOT IN ('results','evidence') OR p_offset<0 OR p_limit NOT BETWEEN 1 AND 1000 THEN
        RAISE EXCEPTION 'Invalid transfer page' USING ERRCODE='22023';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM library_transfers j WHERE j.id=p_job AND j.project_id=p_project
        AND j.principal_kind=current_setting('lodge.principal_kind',true)
        AND j.principal_id=current_setting('lodge.principal_id',true)) THEN
        RAISE EXCEPTION 'Transfer not found' USING ERRCODE='42704';
    END IF;
    SELECT coalesce(jsonb_agg(jsonb_build_object('type',source_type,'id',source_id,'state',state,
        'target',CASE WHEN target IS NULL THEN NULL ELSE jsonb_build_object('type',target->>'type','id',target->>'id') END,
        'tuple_ids',evidence->'tuple_ids','references',coalesce(evidence->'references','[]'::jsonb)) ORDER BY ordinal),'[]'::jsonb)
      INTO output FROM (SELECT * FROM library_transfer_entries e WHERE e.job_id=p_job
          AND (p_mode='evidence' OR e.target IS NOT NULL) ORDER BY e.ordinal OFFSET p_offset LIMIT p_limit) page;
    RETURN output;
END
$fn$;

-- Root, selected-field and emitted-child requirements form independent copy floors.
CREATE FUNCTION lodge_private.retain_copy_evidence(
    p_project uuid,p_kind text,p_source uuid,p_target uuid,p_evidence jsonb
) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE captured uuid[]; requirement uuid; logical_target uuid; target_tenant uuid;
BEGIN
    PERFORM lodge_private.copy_read_floor(p_project,p_kind,p_source,p_target);
    PERFORM lodge_private.copy_access_operations(p_project,p_kind,p_source,p_target);
    IF jsonb_typeof(p_evidence) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Copy evidence is missing' USING ERRCODE='22023';
    END IF;
    SELECT array_agg(value::uuid) INTO captured FROM jsonb_array_elements_text(p_evidence);
    IF EXISTS(SELECT 1 FROM unnest(captured) t(id) WHERE NOT EXISTS(
        SELECT 1 FROM principal_visible_tuples visible JOIN access_tuples a ON a.id=visible.tuple_id
          WHERE visible.tuple_id=t.id AND a.project_id=p_project)) THEN
        RAISE EXCEPTION 'Copy evidence is no longer admitted' USING ERRCODE='42501';
    END IF;
    requirement:=public.lodge_combine_access_tuples(p_project,captured);
    IF requirement IS NOT NULL THEN
        logical_target:=lodge_private.logical_access_target(p_project,p_kind,p_target);
        SELECT tenant_id INTO target_tenant FROM projects WHERE id=p_project;
        INSERT INTO access_requirement_contributions(tenant_id,project_id,target_kind,target_id,source_kind,source_id,tuple_id)
        VALUES(target_tenant,p_project,p_kind,logical_target,'direct',p_target,requirement)
        ON CONFLICT(project_id,target_kind,target_id,property_name,source_kind,source_id) DO UPDATE SET
          tuple_id=public.lodge_combine_access_tuples(p_project,ARRAY[access_requirement_contributions.tuple_id,EXCLUDED.tuple_id]);
        PERFORM public.lodge_recompute_access_requirement(p_project,p_kind,logical_target);
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.retain_copy_evidence(uuid,text,uuid,uuid,jsonb) FROM PUBLIC;

-- A video copy owns fresh backing assets. These exact dependencies are checked
-- against both real source and destination relationships, inside the same TX.
CREATE FUNCTION public.lodge_library_transfer_dependency(
    p_project uuid,p_job uuid,p_lease uuid,p_root jsonb,p_source jsonb,p_target jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job library_transfers%ROWTYPE;
        root_kind text:=p_root->>'type'; source_root uuid:=(p_root->>'source_id')::uuid;
        target_root uuid:=(p_root->>'target_id')::uuid;
        kind text:=p_source->>'type'; source_id uuid:=(p_source->>'id')::uuid;
        target_id uuid:=(p_target->>'id')::uuid; valid boolean:=false;
BEGIN
    PERFORM lodge_private.assert_library_caller(p_project,'library.transfer.dependency',
        jsonb_build_array(p_project,p_job,p_lease,p_root,p_source,p_target));
    SELECT * INTO job FROM library_transfers WHERE id=p_job AND project_id=p_project FOR UPDATE;
    IF NOT FOUND OR job.state<>'running' OR job.cancel_requested OR job.lease_token IS DISTINCT FROM p_lease
       OR job.lease_until IS NULL OR job.lease_until<=clock_timestamp() OR NOT job.plan_ready
       OR job.request->>'operation' IS DISTINCT FROM 'copy'
       OR job.principal_kind IS DISTINCT FROM current_setting('lodge.principal_kind',true)
       OR job.principal_id IS DISTINCT FROM current_setting('lodge.principal_id',true)
       OR NOT EXISTS(SELECT 1 FROM library_transfer_entries e WHERE e.job_id=p_job AND e.state='pending'
           AND e.source_type=root_kind AND e.source_id=source_root)
       OR source_root=target_root OR source_id=target_id OR kind IS DISTINCT FROM p_target->>'type' THEN
        RAISE EXCEPTION 'Dependent copy is no longer admitted' USING ERRCODE='42501';
    END IF;
    IF root_kind='video' AND kind='file' THEN
        SELECT EXISTS(SELECT 1 FROM videos s JOIN videos t ON t.id=target_root
            WHERE s.id=source_root AND s.project_id=p_project AND t.project_id=p_project
              AND s.source_file_id=source_id AND t.source_file_id=target_id) INTO valid;
    ELSIF root_kind='video_workspace' AND kind='video' THEN
        SELECT EXISTS(SELECT 1 FROM video_workspaces s JOIN video_workspaces t ON t.id=target_root
            WHERE s.id=source_root AND s.project_id=p_project AND t.project_id=p_project
              AND s.video_id=source_id AND t.video_id=target_id) INTO valid;
    ELSIF root_kind='video_workspace' AND kind='file' THEN
        SELECT EXISTS(SELECT 1 FROM video_workspaces s JOIN video_workspaces t ON t.id=target_root
            JOIN videos sv ON sv.id=s.video_id JOIN videos tv ON tv.id=t.video_id
            WHERE s.id=source_root AND s.project_id=p_project AND t.project_id=p_project
              AND sv.project_id=p_project AND tv.project_id=p_project
              AND sv.source_file_id=source_id AND tv.source_file_id=target_id) INTO valid;
    END IF;
    IF NOT valid THEN
        RAISE EXCEPTION 'Invalid dependent copy relationship' USING ERRCODE='42501';
    END IF;
    PERFORM public.lodge_admitted_tuple_evidence(p_project,root_kind,source_root,'read',NULL);
    PERFORM lodge_private.retain_copy_evidence(p_project,kind,source_id,target_id,p_source->'tuple_ids');
END
$fn$;

-- Commit a copy and its result atomically on the viewer's ordinary connection.
-- Exact source/target/lease inputs are authorized by the trusted copy service.
CREATE FUNCTION public.lodge_library_transfer_record(
    p_project uuid,p_job uuid,p_lease uuid,p_source jsonb,p_target jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE job library_transfers%ROWTYPE;
        source_folder asset_folders%ROWTYPE;
        target_folder asset_folders%ROWTYPE;
        copy_source uuid := (p_source->>'id')::uuid;
        copy_target uuid := (p_target->>'id')::uuid;
        copy_kind text := p_source->>'type';
BEGIN
    PERFORM lodge_private.assert_library_caller(p_project,'library.transfer.record',jsonb_build_array(p_project,p_job,p_lease,p_source,p_target));
    SELECT * INTO job FROM library_transfers WHERE id=p_job AND project_id=p_project FOR UPDATE;
    IF NOT FOUND OR job.state<>'running' OR job.cancel_requested OR job.lease_token IS DISTINCT FROM p_lease
       OR job.lease_until IS NULL OR job.lease_until<=clock_timestamp()
       OR job.request->>'operation' IS DISTINCT FROM 'copy'
       OR jsonb_typeof(p_source) IS DISTINCT FROM 'object' OR jsonb_typeof(p_target) IS DISTINCT FROM 'object'
       OR job.principal_kind IS DISTINCT FROM current_setting('lodge.principal_kind',true)
       OR job.principal_id IS DISTINCT FROM current_setting('lodge.principal_id',true) THEN
        RAISE EXCEPTION 'Transfer is no longer admitted' USING ERRCODE='42501';
    END IF;
    IF NOT job.plan_ready OR NOT EXISTS(SELECT 1 FROM library_transfer_entries e
        WHERE e.job_id=p_job AND e.source_type=copy_kind AND e.source_id=copy_source) THEN
        RAISE EXCEPTION 'The copy is not in the admitted plan' USING ERRCODE='42501';
    END IF;
    IF EXISTS(SELECT 1 FROM library_transfer_entries e WHERE e.job_id=p_job
        AND e.source_type=copy_kind AND e.source_id=copy_source AND e.state<>'pending') THEN
        RAISE EXCEPTION 'This source was already copied' USING ERRCODE='23514';
    END IF;
    IF copy_kind IS DISTINCT FROM p_target->>'type' OR copy_source=copy_target THEN
        RAISE EXCEPTION 'Invalid copy identity' USING ERRCODE='22023';
    END IF;
    IF copy_kind='folder' THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
        SELECT * INTO source_folder FROM asset_folders WHERE id=copy_source AND project_id=p_project AND trashed_at IS NULL AND purged_at IS NULL;
        SELECT * INTO target_folder FROM asset_folders WHERE id=copy_target AND project_id=p_project AND trashed_at IS NULL AND purged_at IS NULL FOR UPDATE;
        IF source_folder.id IS NULL OR target_folder.id IS NULL OR source_folder.parent_id IS NULL
           OR NOT lodge_private.folder_visible_to_caller(copy_source) THEN
            RAISE EXCEPTION 'Copy source not found' USING ERRCODE='42704';
        END IF;
        UPDATE asset_folders SET retained_access_tuple_id=public.lodge_combine_access_tuples(p_project,
            ARRAY[source_folder.own_access_tuple_id,target_folder.retained_access_tuple_id]) WHERE id=copy_target;
        PERFORM lodge_private.recompute_subtree(p_project,copy_target);
    ELSIF copy_kind='shortcut' THEN
        IF NOT EXISTS(SELECT 1 FROM asset_shortcuts WHERE id=copy_source AND project_id=p_project AND trashed_at IS NULL)
           OR NOT EXISTS(SELECT 1 FROM asset_shortcuts WHERE id=copy_target AND project_id=p_project AND trashed_at IS NULL) THEN
            RAISE EXCEPTION 'Copy source not found' USING ERRCODE='42704';
        END IF;
    ELSE
        PERFORM lodge_private.retain_copy_evidence(p_project,copy_kind,copy_source,copy_target,p_source->'tuple_ids');
    END IF;
    UPDATE library_transfer_entries e SET target=p_target,state='copied',
        evidence=jsonb_build_object('tuple_ids',coalesce(p_source->'tuple_ids','[]'))
      WHERE e.job_id=p_job AND e.source_type=copy_kind AND e.source_id=copy_source;
    UPDATE library_transfers SET completed=completed+1,results_count=results_count+1,
        updated_at=now() WHERE id=p_job;
END
$fn$;

-- Extend the fixed Library assertion audience without broadening another lane.
CREATE OR REPLACE FUNCTION lodge_authorize_library_call(p_payload text,p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt jsonb := lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:library-operation');
BEGIN
    IF receipt->>'operation' NOT IN (
        'library.root','library.folder.create','library.folder.rename','library.paths.create',
        'library.shortcut.create','library.shortcut.rename','library.move','library.folder.access',
        'library.access.names','library.access.vocabulary','library.item.access','library.trash',
        'library.restore','library.delete','library.transfer.create','library.transfer.cancel',
        'library.transfer.dispatch_failed','library.transfer.record','library.transfer.read','library.transfer.dependency'
    ) OR jsonb_array_length(receipt->'targets') IS DISTINCT FROM 1
      OR (receipt->'targets'->>0) !~ '^args:[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Library operation is not authorized' USING ERRCODE='42501';
    END IF;
    PERFORM lodge_private.register_access_authorization(receipt,receipt->>'principal_kind');
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_library_transfer_create(uuid,uuid,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_transfer_cancel(uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_transfer_dispatch_failed(uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_transfer_record(uuid,uuid,uuid,jsonb,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_transfer_dependency(uuid,uuid,uuid,jsonb,jsonb,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_transfer_entries(uuid,uuid,text,bigint,integer) FROM PUBLIC;
