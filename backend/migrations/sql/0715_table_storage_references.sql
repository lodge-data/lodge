CREATE TABLE lodge_private.table_storage_objects (
    project_id uuid NOT NULL,
    tenant_id uuid,
    object_key text NOT NULL,
    producer_table_id uuid NOT NULL,
    storage_kind text NOT NULL DEFAULT 'parquet' CHECK(storage_kind IN ('parquet','iceberg_catalog')),
    state text NOT NULL DEFAULT 'active' CHECK(state IN ('active','deleting','deleted')),
    cleanup_candidate boolean NOT NULL DEFAULT false,
    cleanup_project_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    deletion_started_at timestamptz,
    deleted_at timestamptz,
    PRIMARY KEY(project_id,object_key)
);
CREATE INDEX table_storage_cleanup_candidates ON lodge_private.table_storage_objects(project_id)
    WHERE cleanup_candidate AND state<>'deleted';
CREATE INDEX table_storage_cleanup_consumer ON lodge_private.table_storage_objects(cleanup_project_id)
    WHERE cleanup_candidate AND state<>'deleted';
CREATE INDEX table_storage_producer ON lodge_private.table_storage_objects(producer_table_id,tenant_id,project_id);
CREATE TABLE lodge_private.table_storage_references (
    project_id uuid NOT NULL,
    object_key text NOT NULL,
    source_relation text NOT NULL,
    source_id uuid NOT NULL,
    consumer_project_id uuid NOT NULL,
    PRIMARY KEY(project_id,object_key,source_relation,source_id),
    FOREIGN KEY(project_id,object_key) REFERENCES lodge_private.table_storage_objects(project_id,object_key)
);
CREATE INDEX table_storage_references_source ON lodge_private.table_storage_references(source_relation,source_id);
-- Ownership is immutable evidence, not a live reference. It lets a lineage
-- group retain files a branch/table actually used even after its rows vanish.
CREATE TABLE lodge_private.table_storage_table_objects (
    project_id uuid NOT NULL,
    table_id uuid NOT NULL,
    object_key text NOT NULL,
    PRIMARY KEY(project_id,table_id,object_key),
    FOREIGN KEY(project_id,object_key) REFERENCES lodge_private.table_storage_objects(project_id,object_key)
);
CREATE INDEX table_storage_table_ownership ON lodge_private.table_storage_table_objects(table_id,project_id);
CREATE TABLE lodge_private.table_storage_revision_references (
    project_id uuid NOT NULL,
    tenant_id uuid,
    source_relation text NOT NULL,
    source_id uuid NOT NULL,
    transaction_id uuid NOT NULL,
    PRIMARY KEY(project_id,source_relation,source_id,transaction_id)
);
CREATE INDEX table_storage_revision_requests ON lodge_private.table_storage_revision_references(transaction_id);
REVOKE ALL ON lodge_private.table_storage_objects,lodge_private.table_storage_references,
    lodge_private.table_storage_revision_references,lodge_private.table_storage_table_objects FROM PUBLIC;

CREATE FUNCTION lodge_private.table_storage_lock(p_project uuid) RETURNS void
LANGUAGE sql VOLATILE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT pg_advisory_xact_lock(hashtextextended('table-storage:'||p_project::text,1963))
$fn$;

CREATE FUNCTION lodge_private.table_storage_tokens(p_payload jsonb)
RETURNS TABLE(field_name text,value text) LANGUAGE sql IMMUTABLE
SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH RECURSIVE walk(field_name,value) AS (
        VALUES(''::text,p_payload)
        UNION ALL
        SELECT child.field_name,child.value FROM walk w CROSS JOIN LATERAL (
            SELECT e.key,e.value FROM jsonb_each(CASE WHEN jsonb_typeof(w.value)='object'
                THEN w.value ELSE '{}'::jsonb END) e
            UNION ALL
            SELECT w.field_name,a.value FROM jsonb_array_elements(CASE WHEN jsonb_typeof(w.value)='array'
                THEN w.value ELSE '[]'::jsonb END) a
        ) child(field_name,value)
    ) SELECT lower(replace(field_name,'_','')),value#>>'{}' FROM walk WHERE jsonb_typeof(value)='string'
$fn$;

CREATE FUNCTION lodge_private.table_storage_reference(p_project uuid,p_tenant uuid,
    p_relation text,p_source uuid,p_key text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE producer uuid; referenced_table uuid; endpoint uuid; object_project uuid;
    item lodge_private.table_storage_objects%ROWTYPE;
BEGIN
    IF p_key IS NULL OR p_key LIKE 'iceberg://%' OR
        (p_key NOT LIKE 'datatables/%' AND p_key NOT LIKE 'iceberg-table:%') THEN RETURN; END IF;
    IF p_key ~ '^iceberg-table:[0-9a-f-]{36}$' THEN
        producer:=split_part(p_key,':',2)::uuid;
        SELECT project_id INTO object_project FROM lodge_private.table_storage_objects
            WHERE object_key=p_key AND tenant_id IS NOT DISTINCT FROM p_tenant;
        IF object_project IS NULL THEN
            SELECT project_id INTO object_project FROM public.data_tables
                WHERE id=producer AND tenant_id IS NOT DISTINCT FROM p_tenant;
        END IF;
    ELSIF p_key !~ '^datatables/[0-9a-f-]{36}/[0-9a-f-]{36}(\.parquet|/(transactions/[^/]+|archives/[0-9a-f-]{36})\.parquet)$' THEN
        RAISE EXCEPTION 'Table storage reference is outside its project ownership domain' USING ERRCODE='23514';
    ELSE
        producer:=split_part(split_part(p_key,'/',3),'.',1)::uuid;
        object_project:=split_part(p_key,'/',2)::uuid;
    END IF;
    IF object_project IS NULL OR (object_project<>p_project AND NOT EXISTS(
        SELECT 1 FROM lodge_private.table_storage_objects WHERE project_id=object_project
            AND object_key=p_key AND tenant_id IS NOT DISTINCT FROM p_tenant)) THEN
        RAISE EXCEPTION 'Foreign table storage requires existing same-organization ownership' USING ERRCODE='23514';
    END IF;
    PERFORM lodge_private.table_storage_lock(object_project);
    INSERT INTO lodge_private.table_storage_objects(project_id,tenant_id,object_key,producer_table_id,storage_kind)
        VALUES(object_project,p_tenant,p_key,producer,CASE WHEN p_key LIKE 'iceberg-table:%'
            THEN 'iceberg_catalog' ELSE 'parquet' END) ON CONFLICT DO NOTHING;
    SELECT * INTO item FROM lodge_private.table_storage_objects
        WHERE project_id=object_project AND object_key=p_key FOR UPDATE;
    IF item.tenant_id IS DISTINCT FROM p_tenant OR item.state<>'active' THEN
        RAISE EXCEPTION 'Table storage is being removed or belongs to another organization' USING ERRCODE='55000';
    END IF;
    INSERT INTO lodge_private.table_storage_references(project_id,object_key,source_relation,source_id,consumer_project_id)
        VALUES(object_project,p_key,p_relation,p_source,p_project) ON CONFLICT DO NOTHING;
    UPDATE lodge_private.table_storage_objects SET cleanup_candidate=false
        WHERE project_id=object_project AND object_key=p_key;
    IF p_relation='data_tables' THEN referenced_table:=p_source;
    ELSIF p_relation='data_table_transactions' THEN
        SELECT datatable_id INTO referenced_table FROM public.data_table_transactions WHERE id=p_source;
    ELSIF p_relation='data_table_files' THEN
        SELECT datatable_id INTO referenced_table FROM public.data_table_files WHERE id=p_source;
    END IF;
    INSERT INTO lodge_private.table_storage_table_objects
        SELECT object_project,candidate.table_id,p_key FROM unnest(ARRAY[producer,referenced_table]) candidate(table_id)
        WHERE candidate.table_id IS NOT NULL ON CONFLICT DO NOTHING;
    IF p_relation<>'asset_edges_datatable' THEN
        FOR endpoint IN SELECT DISTINCT candidate.table_id
            FROM unnest(ARRAY[producer,referenced_table]) candidate(table_id)
            WHERE candidate.table_id IS NOT NULL AND EXISTS(
                SELECT 1 FROM public.asset_edges e WHERE e.tenant_id IS NOT DISTINCT FROM p_tenant
                    AND ((e.upstream_kind='datatable' AND e.upstream_id=candidate.table_id)
                        OR (e.downstream_kind='datatable' AND e.downstream_id=candidate.table_id)))
        LOOP
            INSERT INTO lodge_private.table_storage_references
                VALUES(object_project,p_key,'asset_edges_datatable',endpoint,p_project) ON CONFLICT DO NOTHING;
        END LOOP;
    END IF;
END
$fn$;

CREATE FUNCTION lodge_private.table_storage_capture_revision(p_project uuid,p_tenant uuid,
    p_relation text,p_source uuid,p_transaction uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE key text; tx public.data_table_transactions%ROWTYPE;
BEGIN
    SELECT x.* INTO tx FROM public.data_table_transactions x JOIN public.data_tables t ON t.id=x.datatable_id
        WHERE x.id=p_transaction AND t.tenant_id IS NOT DISTINCT FROM p_tenant;
    IF tx.id IS NULL THEN RETURN; END IF;
    IF tx.parquet_object_key LIKE 'iceberg://%' THEN
        PERFORM lodge_private.table_storage_reference(p_project,p_tenant,p_relation,p_source,
            'iceberg-table:'||tx.datatable_id::text);
    END IF;
    FOR key IN SELECT tx.parquet_object_key UNION SELECT tx.delta_object_key UNION
        SELECT f.parquet_object_key FROM public.data_table_files f
        JOIN public.data_table_transactions b ON b.id=f.begin_transaction_id
        LEFT JOIN public.data_table_transactions e ON e.id=f.end_transaction_id
        WHERE f.datatable_id=tx.datatable_id AND b.committed_at<=tx.committed_at
            AND (e.id IS NULL OR e.committed_at>tx.committed_at)
    LOOP
        PERFORM lodge_private.table_storage_reference(p_project,p_tenant,p_relation,p_source,key);
    END LOOP;
END
$fn$;

CREATE FUNCTION lodge_private.table_storage_capture(p_project uuid,p_tenant uuid,
    p_relation text,p_source uuid,p_payload jsonb) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE token record; transaction_id uuid; key text; domain uuid;
BEGIN
    IF p_project IS NULL THEN RETURN; END IF;
    IF p_relation='ontology_operation_input_snapshots' AND jsonb_typeof(p_payload->'snapshot')='string' THEN
        p_payload:=jsonb_set(p_payload,'{snapshot}',(p_payload->>'snapshot')::jsonb);
    END IF;
    -- Lock the old and new ownership domains before replacing any references.
    -- Source identity is global; its files may belong to another project in
    -- the same organization and must survive removal of their producer.
    FOR domain IN WITH tokens AS MATERIALIZED (
        SELECT * FROM lodge_private.table_storage_tokens(p_payload)
    ), domains AS (
        SELECT p_project AS project_id WHERE
            (p_relation='data_tables' AND p_payload->>'storage_format'='iceberg')
            OR EXISTS(SELECT 1 FROM tokens WHERE
                (field_name IN ('parquetobjectkey','archivedparquetkey','deltaobjectkey')
                    AND (value LIKE 'datatables/%' OR value LIKE 'iceberg-table:%'))
                OR (field_name IN ('datatableid','transactionid','livetransactionid',
                    'sourcetransactionid','headtransactionid','transactionids')
                    AND value ~* '^[0-9a-f-]{36}$'))
        UNION SELECT r.project_id FROM lodge_private.table_storage_references r
            WHERE r.source_relation=p_relation AND r.source_id=p_source
        UNION SELECT split_part(value,'/',2)::uuid FROM tokens
            WHERE field_name IN ('parquetobjectkey','archivedparquetkey','deltaobjectkey')
                AND value ~ '^datatables/[0-9a-f-]{36}/'
        UNION SELECT owned.project_id FROM tokens t
            JOIN lodge_private.table_storage_table_objects owned ON owned.table_id=CASE WHEN t.field_name='datatableid' AND t.value ~* '^[0-9a-f-]{36}$' THEN t.value::uuid END
            JOIN lodge_private.table_storage_objects o USING(project_id,object_key)
            WHERE t.field_name='datatableid' AND t.value ~* '^[0-9a-f-]{36}$'
                AND o.tenant_id IS NOT DISTINCT FROM p_tenant
        UNION SELECT parent.project_id FROM tokens t JOIN public.data_table_transactions tx
            ON tx.id=CASE WHEN t.field_name IN ('transactionid','livetransactionid','sourcetransactionid','headtransactionid','transactionids') AND t.value ~* '^[0-9a-f-]{36}$' THEN t.value::uuid END JOIN public.data_tables parent ON parent.id=tx.datatable_id
            WHERE t.field_name IN ('transactionid','livetransactionid','sourcetransactionid',
                'headtransactionid','transactionids') AND t.value ~* '^[0-9a-f-]{36}$'
                AND parent.tenant_id IS NOT DISTINCT FROM p_tenant
    ) SELECT project_id FROM domains ORDER BY project_id
    LOOP
        PERFORM lodge_private.table_storage_lock(domain);
    END LOOP;
    UPDATE lodge_private.table_storage_objects o SET cleanup_candidate=true,cleanup_project_id=p_project
        FROM lodge_private.table_storage_references r WHERE r.project_id=o.project_id
            AND r.object_key=o.object_key
            AND r.source_relation=p_relation AND r.source_id=p_source;
    UPDATE lodge_private.table_storage_references SET consumer_project_id=p_project
        WHERE source_relation=p_relation AND source_id=p_source
            AND EXISTS(SELECT 1 FROM public.projects WHERE id=p_project);
    DELETE FROM lodge_private.table_storage_references WHERE source_relation=p_relation AND source_id=p_source;
    DELETE FROM lodge_private.table_storage_revision_references WHERE source_relation=p_relation AND source_id=p_source;
    IF p_relation='data_tables' AND p_payload->>'storage_format'='iceberg' THEN
        PERFORM lodge_private.table_storage_reference(p_project,p_tenant,p_relation,p_source,
            'iceberg-table:'||p_source::text);
    END IF;
    FOR token IN SELECT DISTINCT * FROM lodge_private.table_storage_tokens(p_payload) LOOP
        IF token.field_name IN ('parquetobjectkey','archivedparquetkey','deltaobjectkey') THEN
            PERFORM lodge_private.table_storage_reference(p_project,p_tenant,p_relation,p_source,token.value);
        ELSIF token.field_name IN ('transactionid','livetransactionid','sourcetransactionid',
            'headtransactionid','transactionids') AND token.value ~* '^[0-9a-f-]{36}$' THEN
            transaction_id:=token.value::uuid;
            INSERT INTO lodge_private.table_storage_revision_references
                VALUES(p_project,p_tenant,p_relation,p_source,transaction_id) ON CONFLICT DO NOTHING;
            PERFORM lodge_private.table_storage_capture_revision(p_project,p_tenant,p_relation,p_source,transaction_id);
        ELSIF token.field_name='datatableid' AND token.value ~* '^[0-9a-f-]{36}$' THEN
            FOR key IN SELECT o.object_key FROM lodge_private.table_storage_table_objects owned
                JOIN lodge_private.table_storage_objects o USING(project_id,object_key)
                WHERE o.tenant_id IS NOT DISTINCT FROM p_tenant
                    AND owned.table_id=token.value::uuid AND o.state='active'
            LOOP
                PERFORM lodge_private.table_storage_reference(p_project,p_tenant,p_relation,p_source,key);
            END LOOP;
        END IF;
    END LOOP;
    IF p_payload->>'asset_kind'='datatable' AND p_payload->>'asset_id' ~* '^[0-9a-f-]{36}$' THEN
        INSERT INTO lodge_private.table_storage_table_objects
            SELECT project_id,(p_payload->>'asset_id')::uuid,object_key
            FROM lodge_private.table_storage_references WHERE source_relation=p_relation AND source_id=p_source ON CONFLICT DO NOTHING;
    END IF;
END
$fn$;

CREATE FUNCTION lodge_private.table_storage_source_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved jsonb; project uuid; tenant uuid; source uuid; request record; tx uuid; parent uuid;
BEGIN
    saved:=CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    IF TG_OP='UPDATE' AND TG_TABLE_NAME IN ('asset_versions','workspace_snapshots',
        'datatable_schema_snapshots','ontology_operation_input_snapshots','asset_materializations')
        AND (saved->'snapshot',saved->'state',saved->'schema_snapshot',saved->'metadata_json',
             saved->'project_id',saved->'tenant_id') IS NOT DISTINCT FROM
            (to_jsonb(OLD)->'snapshot',to_jsonb(OLD)->'state',to_jsonb(OLD)->'schema_snapshot',
             to_jsonb(OLD)->'metadata_json',to_jsonb(OLD)->'project_id',to_jsonb(OLD)->'tenant_id') THEN
        RETURN NEW;
    END IF;
    source:=(saved->>'id')::uuid;
    project:=nullif(saved->>'project_id','')::uuid;
    tenant:=nullif(saved->>'tenant_id','')::uuid;
    IF TG_TABLE_NAME IN ('data_table_transactions','data_table_files') THEN
        parent:=(saved->>'datatable_id')::uuid;
        SELECT t.project_id,t.tenant_id INTO project,tenant FROM public.data_tables t WHERE id=parent;
        -- During a cascade the parent row may already be invisible. Retained
        -- references carry the original domain until the final source is removed.
        IF project IS NULL THEN
            SELECT o.project_id,o.tenant_id INTO project,tenant FROM lodge_private.table_storage_references r
                JOIN lodge_private.table_storage_objects o USING(project_id,object_key)
                WHERE r.source_relation=TG_TABLE_NAME AND r.source_id=source LIMIT 1;
        END IF;
    END IF;
    IF project IS NULL THEN RETURN coalesce(NEW,OLD); END IF;
    IF TG_OP='DELETE' THEN
        PERFORM lodge_private.table_storage_capture(project,tenant,TG_TABLE_NAME,source,'{}'::jsonb);
        IF TG_TABLE_NAME='data_tables' THEN
            UPDATE lodge_private.table_storage_objects SET cleanup_candidate=true,cleanup_project_id=project
                WHERE project_id=project AND producer_table_id=source;
        END IF;
    ELSE
        PERFORM lodge_private.table_storage_capture(project,tenant,TG_TABLE_NAME,source,saved);
        IF TG_TABLE_NAME='data_table_transactions' THEN tx:=source;
        ELSIF TG_TABLE_NAME='data_table_files' THEN tx:=(saved->>'begin_transaction_id')::uuid; END IF;
        IF tx IS NOT NULL THEN
            FOR request IN SELECT * FROM lodge_private.table_storage_revision_references WHERE transaction_id=tx LOOP
                PERFORM lodge_private.table_storage_capture_revision(request.project_id,request.tenant_id,
                    request.source_relation,request.source_id,tx);
            END LOOP;
        END IF;
    END IF;
    RETURN coalesce(NEW,OLD);
END
$fn$;

CREATE FUNCTION lodge_private.table_storage_edge_consumer(p_edge jsonb) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE endpoint text; relation text; result uuid;
BEGIN
    FOREACH endpoint IN ARRAY ARRAY['downstream','upstream'] LOOP
        relation:=lodge_private.access_asset_table(p_edge->>(endpoint||'_kind'));
        IF relation IS NULL THEN CONTINUE; END IF;
        EXECUTE format('SELECT project_id FROM public.%I WHERE id=$1 AND tenant_id IS NOT DISTINCT FROM $2',relation)
            INTO result USING (p_edge->>(endpoint||'_id'))::uuid,(p_edge->>'tenant_id')::uuid;
        IF result IS NOT NULL THEN RETURN result; END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.table_storage_lineage_group(p_table uuid,p_tenant uuid,p_consumer uuid DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE domain record; item record;
BEGIN
    IF p_consumer IS NULL THEN
        SELECT lodge_private.table_storage_edge_consumer(to_jsonb(e)) INTO p_consumer
            FROM public.asset_edges e WHERE e.tenant_id IS NOT DISTINCT FROM p_tenant
                AND ((e.upstream_kind='datatable' AND e.upstream_id=p_table)
                    OR (e.downstream_kind='datatable' AND e.downstream_id=p_table))
            ORDER BY e.id LIMIT 1;
    END IF;
    IF p_consumer IS NULL THEN
        SELECT consumer_project_id INTO p_consumer FROM lodge_private.table_storage_references
            WHERE source_relation='asset_edges_datatable' AND source_id=p_table LIMIT 1;
    END IF;
    FOR domain IN SELECT DISTINCT o.project_id,o.tenant_id
        FROM lodge_private.table_storage_table_objects owned
        JOIN lodge_private.table_storage_objects o USING(project_id,object_key)
        WHERE owned.table_id=p_table AND o.tenant_id IS NOT DISTINCT FROM p_tenant
        ORDER BY project_id
    LOOP
        PERFORM lodge_private.table_storage_lock(domain.project_id);
        IF EXISTS(SELECT 1 FROM public.asset_edges e WHERE e.tenant_id IS NOT DISTINCT FROM p_tenant
            AND ((e.upstream_kind='datatable' AND e.upstream_id=p_table)
                OR (e.downstream_kind='datatable' AND e.downstream_id=p_table))) THEN
            -- Only the first edge creates a group. Newly registered source
            -- objects join it in table_storage_reference; subsequent per-row
            -- lineage edges must not rescan every file in the table.
            IF EXISTS(SELECT 1 FROM lodge_private.table_storage_references
                WHERE project_id=domain.project_id AND source_relation='asset_edges_datatable'
                    AND source_id=p_table) THEN CONTINUE; END IF;
            FOR item IN SELECT o.object_key FROM lodge_private.table_storage_table_objects owned
                JOIN lodge_private.table_storage_objects o USING(project_id,object_key)
                WHERE owned.project_id=domain.project_id AND owned.table_id=p_table AND o.state='active'
            LOOP
                PERFORM lodge_private.table_storage_reference(coalesce(p_consumer,domain.project_id),domain.tenant_id,
                    'asset_edges_datatable',p_table,item.object_key);
            END LOOP;
        ELSE
            PERFORM lodge_private.table_storage_capture(coalesce(p_consumer,domain.project_id),domain.tenant_id,
                'asset_edges_datatable',p_table,'{}'::jsonb);
        END IF;
    END LOOP;
END
$fn$;

CREATE FUNCTION lodge_private.table_storage_lineage_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE edge jsonb; old_edge jsonb; endpoint record; consumer uuid;
BEGIN
    edge:=CASE WHEN TG_OP='DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    old_edge:=CASE WHEN TG_OP='INSERT' THEN '{}'::jsonb ELSE to_jsonb(OLD) END;
    consumer:=coalesce(lodge_private.table_storage_edge_consumer(edge),
        lodge_private.table_storage_edge_consumer(old_edge));
    FOR endpoint IN SELECT DISTINCT (pair.value->>'id')::uuid AS id,
        (pair.value->>'tenant')::uuid AS tenant FROM jsonb_array_elements(jsonb_build_array(
            jsonb_build_object('kind',edge->>'upstream_kind','id',edge->>'upstream_id','tenant',edge->>'tenant_id'),
            jsonb_build_object('kind',edge->>'downstream_kind','id',edge->>'downstream_id','tenant',edge->>'tenant_id'),
            jsonb_build_object('kind',old_edge->>'upstream_kind','id',old_edge->>'upstream_id','tenant',old_edge->>'tenant_id'),
            jsonb_build_object('kind',old_edge->>'downstream_kind','id',old_edge->>'downstream_id','tenant',old_edge->>'tenant_id')
        )) pair WHERE pair.value->>'kind'='datatable' ORDER BY id
    LOOP
        PERFORM lodge_private.table_storage_lineage_group(endpoint.id,endpoint.tenant,consumer);
    END LOOP;
    RETURN coalesce(NEW,OLD);
END
$fn$;

-- Triggers and the backfill are installed by the migration (0715): triggers in
-- short lock-retried steps, then the backfill in small committed batches, so no
-- write to these tables waits on the backfill.
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
