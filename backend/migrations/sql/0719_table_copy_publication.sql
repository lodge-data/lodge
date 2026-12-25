-- A copied table has one fresh head. Its receipt describes every database row
-- the publisher may write, rather than exempting an entire destination asset.
CREATE TABLE lodge_private.table_copy_publications(
    transaction_id xid8 NOT NULL,
    project_id uuid NOT NULL,
    target_id uuid NOT NULL,
    actor text NOT NULL,
    principal_kind text NOT NULL,
    source_id uuid NOT NULL,
    source_manifest text NOT NULL,
    columns text[] NOT NULL,
    expected jsonb NOT NULL,
    PRIMARY KEY(transaction_id,target_id)
);
REVOKE ALL ON lodge_private.table_copy_publications FROM PUBLIC;

CREATE FUNCTION lodge_private.table_copy_expected(p_table text,p_value jsonb) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE result jsonb;
BEGIN
    IF p_table NOT IN ('data_tables','data_table_transactions','data_table_files',
        'data_table_branches','data_table_stats') THEN RETURN NULL; END IF;
    EXECUTE format('SELECT to_jsonb(jsonb_populate_record(NULL::public.%I,$1))',p_table)
        INTO result USING p_value;
    RETURN result-ARRAY['created_at','updated_at'];
END
$fn$;

CREATE FUNCTION lodge_private.table_copy_write_allowed(p_project uuid,p_target uuid,
    p_table text,p_old jsonb,p_new jsonb) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt lodge_private.table_copy_publications%ROWTYPE; entry jsonb;
BEGIN
    SELECT * INTO receipt FROM lodge_private.table_copy_publications
        WHERE transaction_id=pg_current_xact_id() AND project_id=p_project AND target_id=p_target;
    IF receipt.target_id IS NULL THEN RETURN false; END IF;
    IF coalesce((receipt.expected->>'branch_publication')::boolean,false) THEN
        IF coalesce((receipt.expected->>'complete')::boolean,false)
            OR NOT lodge_private.table_branch_publication_current(receipt) THEN RETURN false; END IF;
    ELSE
        IF receipt.actor IS DISTINCT FROM current_setting('lodge.principal_id',true)
            OR receipt.principal_kind IS DISTINCT FROM current_setting('lodge.principal_kind',true)
            OR NOT lodge_private.transfer_principal_current(p_project) THEN RETURN false; END IF;
        PERFORM lodge_private.table_selection_admit(p_project,receipt.source_id,'export',receipt.columns);
    END IF;
    IF receipt.source_manifest IS DISTINCT FROM lodge_private.table_selection_snapshot(receipt.source_id)
        THEN RETURN false; END IF;
    FOR entry IN SELECT value FROM jsonb_array_elements(coalesce(receipt.expected->p_table,'[]'::jsonb)) LOOP
        IF lodge_private.table_copy_expected(p_table,p_old) IS NOT DISTINCT FROM
                lodge_private.table_copy_expected(p_table,entry->'old')
            AND lodge_private.table_copy_expected(p_table,p_new) IS NOT DISTINCT FROM
                lodge_private.table_copy_expected(p_table,entry->'new') THEN RETURN true; END IF;
    END LOOP;
    RETURN false;
END
$fn$;

CREATE FUNCTION lodge_private.publish_table_snapshot(p_claim jsonb,p_body text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; body jsonb; source public.data_tables%ROWTYPE;
    destination public.data_tables%ROWTYPE; project uuid; source_id uuid; target uuid;
    columns text[]; head uuid; rows bigint; total bigint; file_index integer:=0; item jsonb; before_row jsonb;
    after_row jsonb; expected jsonb; actual jsonb; selected_schema jsonb;
BEGIN
    claim:=p_claim;
    project:=(claim->>'project')::uuid; source_id:=(claim->>'source')::uuid;
    target:=(claim->>'destination')::uuid;
    columns:=ARRAY(SELECT jsonb_array_elements_text(claim->'columns'));
    SELECT * INTO source FROM public.data_tables WHERE id=source_id AND project_id=project;
    SELECT * INTO destination FROM public.data_tables WHERE id=target AND project_id=project FOR UPDATE;
    IF destination.id IS NULL OR destination.tenant_id IS DISTINCT FROM source.tenant_id
        OR destination.live_transaction_id IS NOT NULL OR destination.archived_parquet_key IS NOT NULL
        OR destination.row_count<>0 OR destination.archived_at IS NOT NULL
        OR destination.project_branch_id::text IS DISTINCT FROM claim->>'destination_branch'
        OR claim->>'manifest' IS DISTINCT FROM lodge_private.table_selection_snapshot(source_id)
        OR claim->>'head' IS DISTINCT FROM source.live_transaction_id::text
        OR (NOT coalesce((claim->>'branch_publication')::boolean,false)
            AND NOT lodge_private.history_caller_can_read(project,destination.tenant_id,destination.access_tuple_id))
        OR EXISTS(SELECT 1 FROM public.data_table_transactions WHERE datatable_id=target)
        OR EXISTS(SELECT 1 FROM public.data_table_files WHERE datatable_id=target)
        OR EXISTS(SELECT 1 FROM public.data_table_branches WHERE datatable_id=target)
        OR EXISTS(SELECT 1 FROM public.data_table_stats WHERE datatable_id=target) THEN
        RAISE EXCEPTION 'Fresh destination or selected source changed' USING ERRCODE='42501';
    END IF;
    body:=p_body::jsonb;
    before_row:=body->'before'; after_row:=body->'after';
    SELECT to_jsonb(t) INTO actual FROM public.data_tables t WHERE id=target;
    head:=(body->'transaction'->>'id')::uuid;
    rows:=(body->'transaction'->>'row_count')::bigint;
    SELECT jsonb_agg(c.value ORDER BY selected.ordinal) INTO selected_schema
        FROM unnest(columns) WITH ORDINALITY selected(name,ordinal)
        JOIN LATERAL jsonb_array_elements(source.columns::jsonb) c(value) ON c.value->>'name'=selected.name;
    IF before_row IS DISTINCT FROM actual OR rows<0
        OR lodge_private.table_copy_expected('data_tables',after_row)-ARRAY['live_transaction_id','row_count']
            IS DISTINCT FROM lodge_private.table_copy_expected('data_tables',before_row)-ARRAY['live_transaction_id','row_count']
        OR after_row->>'live_transaction_id' IS DISTINCT FROM head::text
        OR (after_row->>'row_count')::bigint IS DISTINCT FROM rows
        OR body->'transaction'->>'datatable_id' IS DISTINCT FROM target::text
        OR body->'transaction'->>'parent_transaction_id' IS NOT NULL
        OR body->'transaction'->>'transaction_type' IS DISTINCT FROM 'snapshot'
        OR body->'transaction'->'schema_snapshot' IS DISTINCT FROM destination.columns::jsonb
        OR selected_schema IS DISTINCT FROM (SELECT jsonb_agg(value ORDER BY ordinal)
            FROM jsonb_array_elements(destination.columns::jsonb) WITH ORDINALITY c(value,ordinal)
            WHERE value->>'name' NOT IN (%INTERNAL_TABLE_COLUMNS%))
        OR (body->'transaction'->>'effective_row_count')::bigint IS DISTINCT FROM rows
        OR body->'branch'->>'datatable_id' IS DISTINCT FROM target::text
        OR body->'branch'->>'head_transaction_id' IS DISTINCT FROM head::text
        OR body->'branch'->>'name' IS DISTINCT FROM 'main'
        OR body->'branch'->>'is_default' IS DISTINCT FROM 'true'
        OR body->'stats'->>'datatable_id' IS DISTINCT FROM target::text
        OR (body->'stats'->>'record_count')::bigint IS DISTINCT FROM rows
        OR (body->'stats'->>'next_row_id')::bigint IS DISTINCT FROM rows
        OR jsonb_typeof(body->'files') IS DISTINCT FROM 'array'
        OR jsonb_typeof(body->'artifacts') IS DISTINCT FROM 'array'
        OR jsonb_array_length(body->'artifacts')=0 THEN
        RAISE EXCEPTION 'Complete single-head publication required' USING ERRCODE='42501';
    END IF;
    FOR item IN SELECT body->'transaction' UNION ALL SELECT body->'branch'
        UNION ALL SELECT body->'stats' UNION ALL SELECT value FROM jsonb_array_elements(body->'files') LOOP
        IF item->>'tenant_id' IS DISTINCT FROM destination.tenant_id::text
            OR item->>'project_branch_id' IS DISTINCT FROM destination.project_branch_id::text THEN
            RAISE EXCEPTION 'Exact destination ownership required' USING ERRCODE='42501';
        END IF;
    END LOOP;
    total:=0;
    FOR item IN SELECT value FROM jsonb_array_elements(body->'files') LOOP
        IF item->>'datatable_id' IS DISTINCT FROM target::text
            OR item->>'begin_transaction_id' IS DISTINCT FROM head::text
            OR item->>'end_transaction_id' IS NOT NULL OR item->>'content' IS DISTINCT FROM 'data'
            OR (item->>'row_count')::bigint<0 OR (item->>'row_id_start')::bigint<>total
            OR (item->>'file_order')::int IS DISTINCT FROM file_index
            OR NOT EXISTS(SELECT 1 FROM jsonb_array_elements(body->'artifacts') artifact
                WHERE artifact->>'key'=item->>'parquet_object_key'
                    AND (artifact->>'size')::bigint=(item->>'size_bytes')::bigint
                    AND artifact->>'sha256'=item->'metadata_json'->>'copy_sha256') THEN
            RAISE EXCEPTION 'Exact copied data files required' USING ERRCODE='42501';
        END IF;
        total:=total+(item->>'row_count')::bigint; file_index:=file_index+1;
    END LOOP;
    IF destination.storage_format='native' AND (total<>rows OR jsonb_array_length(body->'files')=0
        OR body->'transaction'->>'parquet_object_key' IS DISTINCT FROM body->'files'->0->>'parquet_object_key'
        OR (body->'stats'->>'active_file_count')::int<>jsonb_array_length(body->'files')) THEN
        RAISE EXCEPTION 'Complete native file manifest required' USING ERRCODE='42501';
    ELSIF destination.storage_format='iceberg' AND (jsonb_array_length(body->'files')<>0
        OR body->'transaction'->>'iceberg_snapshot_id' IS NULL
        OR body->'transaction'->>'parquet_object_key' NOT LIKE 'iceberg://%'
        OR (body->'stats'->>'active_file_count')::int<>0) THEN
        RAISE EXCEPTION 'Exact Iceberg snapshot required' USING ERRCODE='42501';
    END IF;
    FOR item IN SELECT value FROM jsonb_array_elements(body->'artifacts') LOOP
        IF NOT coalesce(item->>'sha256' ~ '^[0-9a-f]{64}$',false)
            OR NOT coalesce((item->>'size')::bigint>=0,false)
            OR NOT coalesce(length(item->>'key')>0,false)
            OR (destination.storage_format='native' AND item->>'key' NOT LIKE
                'datatables/'||project::text||'/'||target::text||'/transactions/'||head::text||'_%'
                AND (NOT coalesce((claim->>'branch_publication')::boolean,false)
                    OR item->>'key'<>'datatables/'||project::text||'/'||target::text||'/transactions/'||head::text||'.parquet')) THEN
            RAISE EXCEPTION 'Complete generated artifact hashes required' USING ERRCODE='42501';
        END IF;
        IF NOT EXISTS(SELECT 1 FROM lodge_private.table_storage_objects o
            WHERE o.project_id=project AND o.tenant_id IS NOT DISTINCT FROM destination.tenant_id
                AND o.producer_table_id=target AND o.object_key=item->>'key' AND o.state='active'
                AND o.allocation_id=(claim->>'allocation')::uuid AND o.allocation_transaction=pg_current_xact_id()) THEN
            RAISE EXCEPTION 'Durable exact output allocation required' USING ERRCODE='42501';
        END IF;
    END LOOP;
    IF (SELECT count(*) FROM lodge_private.table_storage_objects o
        WHERE o.allocation_id=(claim->>'allocation')::uuid)<>jsonb_array_length(body->'artifacts') THEN
        RAISE EXCEPTION 'Complete allocated output manifest required' USING ERRCODE='42501';
    END IF;
    expected:=jsonb_build_object('data_tables',jsonb_build_array(jsonb_build_object('old',before_row,'new',after_row)),
        'data_table_transactions',jsonb_build_array(jsonb_build_object('new',body->'transaction')),
        'data_table_branches',jsonb_build_array(jsonb_build_object('new',body->'branch')),
        'data_table_stats',jsonb_build_array(jsonb_build_object('new',body->'stats')),
        'data_table_files',(SELECT coalesce(jsonb_agg(jsonb_build_object('new',value)),'[]'::jsonb)
            FROM jsonb_array_elements(body->'files')));
    IF coalesce((claim->>'branch_publication')::boolean,false) THEN
        expected:=expected||jsonb_build_object('branch_publication',true,'branch_rows',0,
            'source_head',source.live_transaction_id,'allocation',claim->>'allocation',
            'artifacts',body->'artifacts','complete',false);
    END IF;
    DELETE FROM lodge_private.table_copy_publications
    WHERE (transaction_id,target_id) IN (
        SELECT old.transaction_id,old.target_id FROM lodge_private.table_copy_publications old
        WHERE old.transaction_id<>pg_current_xact_id()
        ORDER BY old.transaction_id,old.target_id LIMIT 100 FOR UPDATE SKIP LOCKED
    );
    INSERT INTO lodge_private.table_copy_publications VALUES(pg_current_xact_id(),project,target,
        coalesce(claim->>'actor',''),coalesce(claim->>'principal_kind',''),source_id,claim->>'manifest',columns,expected);
    INSERT INTO public.data_table_transactions SELECT (jsonb_populate_record(NULL::public.data_table_transactions,body->'transaction')).*;
    INSERT INTO public.data_table_branches SELECT (jsonb_populate_record(NULL::public.data_table_branches,body->'branch')).*;
    INSERT INTO public.data_table_files SELECT (jsonb_populate_record(NULL::public.data_table_files,value)).*
        FROM jsonb_array_elements(body->'files');
    INSERT INTO public.data_table_stats(datatable_id,tenant_id,project_branch_id,record_count,
        next_row_id,total_size_bytes,active_file_count)
    SELECT datatable_id,tenant_id,project_branch_id,record_count,next_row_id,total_size_bytes,active_file_count
        FROM jsonb_populate_record(NULL::public.data_table_stats,body->'stats');
    UPDATE public.data_tables SET live_transaction_id=head,row_count=rows WHERE id=target;
    INSERT INTO lodge_private.table_storage_references(project_id,object_key,source_relation,source_id,consumer_project_id)
        SELECT project,object_key,'data_tables',target,project FROM lodge_private.table_storage_objects
        WHERE allocation_id=(claim->>'allocation')::uuid AND storage_kind='iceberg_file'
        ON CONFLICT DO NOTHING;
    INSERT INTO lodge_private.table_storage_table_objects(project_id,table_id,object_key)
        SELECT project,target,object_key FROM lodge_private.table_storage_objects
        WHERE allocation_id=(claim->>'allocation')::uuid ON CONFLICT DO NOTHING;
    UPDATE lodge_private.table_storage_objects SET cleanup_candidate=false
        WHERE allocation_id=(claim->>'allocation')::uuid;
    RETURN head;
END
$fn$;

CREATE FUNCTION lodge_publish_table_copy(p_payload text,p_signature text,p_body text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; project uuid; source_id uuid; target uuid; columns text[];
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:table-copy-publication');
    project:=(claim->>'project')::uuid; source_id:=(claim->>'source')::uuid;
    target:=(claim->>'destination')::uuid;
    columns:=ARRAY(SELECT jsonb_array_elements_text(claim->'columns'));
    IF claim->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR claim->>'actor' IS DISTINCT FROM current_setting('lodge.principal_id',true)
        OR claim->>'principal_kind' IS DISTINCT FROM current_setting('lodge.principal_kind',true)
        OR claim->>'tenant' IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
        OR claim->>'body_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_body,'UTF8'),'sha256'),'hex')
        OR source_id=target THEN
        RAISE EXCEPTION 'Exact table copy publication required' USING ERRCODE='42501';
    END IF;
    PERFORM lodge_private.table_selection_admit(project,source_id,'export',columns);
    RETURN lodge_private.publish_table_snapshot(claim-'branch_publication',p_body);
END
$fn$;

CREATE FUNCTION lodge_private.guard_table_copy_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE row_data jsonb:=CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    target uuid; project uuid;
BEGIN
    target:=CASE WHEN TG_TABLE_NAME='data_tables' THEN (row_data->>'id')::uuid
        ELSE (row_data->>'datatable_id')::uuid END;
    SELECT project_id INTO project FROM lodge_private.table_copy_publications
        WHERE transaction_id=pg_current_xact_id() AND target_id=target
            AND NOT (coalesce((expected->>'branch_publication')::boolean,false)
                AND coalesce((expected->>'complete')::boolean,false));
    IF project IS NOT NULL AND NOT lodge_private.table_copy_write_allowed(project,target,TG_TABLE_NAME,
        CASE WHEN TG_OP='INSERT' THEN NULL ELSE to_jsonb(OLD) END,
        CASE WHEN TG_OP='DELETE' THEN NULL ELSE to_jsonb(NEW) END) THEN
        RAISE EXCEPTION 'Write differs from exact table copy publication' USING ERRCODE='42501';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END
$fn$;
DO $guards$ DECLARE relation text; BEGIN
    FOREACH relation IN ARRAY ARRAY['data_tables','data_table_transactions','data_table_files',
        'data_table_branches','data_table_stats'] LOOP
        EXECUTE format('CREATE TRIGGER table_copy_exact_write BEFORE INSERT OR UPDATE OR DELETE ON public.%I '
            'FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_table_copy_write()',relation);
    END LOOP;
END $guards$;
REVOKE ALL ON FUNCTION lodge_publish_table_copy(text,text,text) FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_publish_table_copy(text,text,text) TO lodge_app;
END IF; END $grant$;
