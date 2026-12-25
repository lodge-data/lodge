-- Every immediate command is signed and transaction-bound. Durable authority is
-- immutable to runtime SQL and is independent of filters_json and progress rows.
CREATE OR REPLACE FUNCTION lodge_network_analysis_command(p_payload text,p_signature text,p_data text DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; command text; saved lodge_private.network_analysis_receipts%ROWTYPE;
    job public.network_graph_artifact_requests%ROWTYPE; projection public.network_graph_projections%ROWTYPE;
    identity text; data jsonb; counts jsonb; label text; expected bigint; rows_count bigint; communities_count bigint; output jsonb;
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:network-analysis');
    IF proof-ARRAY['v','aud','iat','exp','nonce','command','request','transaction','worker','principal_kind',
        'principal_id','tenant','branch','projection','operation','embed','identity','generation','data_sha256',
        'offset','limit','type_kind']<>'{}'::jsonb
        OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text THEN
        RAISE EXCEPTION 'Invalid analysis command' USING ERRCODE='42501';
    END IF;
    command:=proof->>'command';
    SELECT * INTO job FROM public.network_graph_artifact_requests WHERE id=(proof->>'request')::uuid;
    IF NOT FOUND OR job.variant<>'analysis' OR job.request_kind<>'internal' OR job.token_id IS NOT NULL
       OR job.include_labels OR job.color_property IS NOT NULL OR job.max_nodes IS NOT NULL
       OR job.max_edges IS NOT NULL OR coalesce(job.bbox_json::jsonb,'null'::jsonb)<>'null'::jsonb THEN
        RAISE EXCEPTION 'Analysis request is unavailable' USING ERRCODE='42501';
    END IF;
    SELECT * INTO projection FROM public.network_graph_projections WHERE id=job.projection_id;
    IF NOT FOUND OR projection.project_id<>job.project_id
       OR projection.tenant_id IS DISTINCT FROM job.tenant_id
       OR projection.project_branch_id IS DISTINCT FROM job.project_branch_id THEN
        RAISE EXCEPTION 'Analysis scope changed' USING ERRCODE='42501';
    END IF;
    IF command='authorize' THEN
        IF coalesce((proof->>'worker')::boolean,true)
          OR proof->>'principal_kind' IS DISTINCT FROM current_setting('lodge.principal_kind',true)
          OR proof->>'principal_id' IS DISTINCT FROM current_setting('lodge.principal_id',true)
          OR (proof->>'tenant')::uuid IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')::uuid
          OR (proof->>'tenant')::uuid IS DISTINCT FROM job.tenant_id
          OR (proof->>'branch')::uuid IS DISTINCT FROM job.project_branch_id
          OR (proof->>'projection')::uuid IS DISTINCT FROM job.projection_id
          OR proof->>'operation' IS NULL OR proof->>'operation' NOT IN ('aggregate','embed','read')
          OR proof->'embed' IS NULL
          OR (proof->>'principal_kind' IN ('guest','public_app') AND (proof->>'embed')::boolean IS DISTINCT FROM true)
          OR job.status NOT IN ('queued','running') OR job.cancel_requested_at IS NOT NULL THEN
            RAISE EXCEPTION 'Current analysis authority is required' USING ERRCODE='42501';
        END IF;
        identity:=lodge_private.network_analysis_identity(job.projection_id,proof->>'principal_kind',
            proof->>'principal_id',proof->>'operation',(proof->>'embed')::boolean);
        IF identity IS NULL OR identity IS DISTINCT FROM proof->>'identity' THEN
            RAISE EXCEPTION 'Analysis access changed' USING ERRCODE='42501';
        END IF;
        SELECT * INTO saved FROM lodge_private.network_analysis_receipts WHERE request_id=job.id;
        IF FOUND AND (saved.principal_kind IS DISTINCT FROM proof->>'principal_kind'
            OR saved.principal_id IS DISTINCT FROM proof->>'principal_id'
            OR saved.operation IS DISTINCT FROM proof->>'operation'
            OR saved.embed IS DISTINCT FROM (proof->>'embed')::boolean) THEN
            RAISE EXCEPTION 'Analysis belongs to another reader' USING ERRCODE='42501';
        END IF;
        IF saved.request_id IS NOT NULL AND saved.identity=identity
            AND saved.request_digest=lodge_private.network_analysis_request_digest(job.id)
            AND (NOT saved.claimed OR job.status='running') THEN RETURN '{}'::jsonb; END IF;
        IF job.status<>'queued' THEN RAISE EXCEPTION 'Analysis is already running' USING ERRCODE='42501'; END IF;
        INSERT INTO lodge_private.network_analysis_receipts(request_id,project_id,projection_id,tenant_id,branch_id,
            principal_kind,principal_id,operation,embed,identity,request_digest)
        VALUES(job.id,job.project_id,job.projection_id,job.tenant_id,job.project_branch_id,
            proof->>'principal_kind',proof->>'principal_id',proof->>'operation',(proof->>'embed')::boolean,
            identity,lodge_private.network_analysis_request_digest(job.id))
        ON CONFLICT(request_id) DO UPDATE SET identity=EXCLUDED.identity,request_digest=EXCLUDED.request_digest,
            generation=gen_random_uuid(),claimed=false,summary=NULL;
        DELETE FROM lodge_private.network_analysis_metrics WHERE request_id=job.id;
        DELETE FROM lodge_private.network_analysis_communities WHERE request_id=job.id;
        DELETE FROM lodge_private.network_analysis_types WHERE request_id=job.id;
        RETURN '{}'::jsonb;
    END IF;
    SELECT * INTO saved FROM lodge_private.network_analysis_receipts WHERE request_id=job.id;
    IF NOT FOUND OR saved.project_id<>job.project_id OR saved.projection_id<>job.projection_id
       OR saved.tenant_id IS DISTINCT FROM job.tenant_id OR saved.branch_id IS DISTINCT FROM job.project_branch_id
       OR saved.request_digest IS DISTINCT FROM lodge_private.network_analysis_request_digest(job.id) THEN
        RAISE EXCEPTION 'Analysis request authority changed' USING ERRCODE='42501';
    END IF;
    IF command IN ('owner','read','communities','types') THEN
        IF coalesce((proof->>'worker')::boolean,true)
          OR proof->>'principal_kind' IS DISTINCT FROM saved.principal_kind
          OR proof->>'principal_id' IS DISTINCT FROM saved.principal_id
          OR proof->>'principal_kind' IS DISTINCT FROM current_setting('lodge.principal_kind',true)
          OR proof->>'principal_id' IS DISTINCT FROM current_setting('lodge.principal_id',true)
          OR (proof->>'tenant')::uuid IS DISTINCT FROM saved.tenant_id
          OR (proof->>'tenant')::uuid IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')::uuid
          OR (proof->>'branch')::uuid IS DISTINCT FROM saved.branch_id
          OR (proof->>'embed')::boolean IS DISTINCT FROM saved.embed THEN
            RAISE EXCEPTION 'Analysis belongs to another reader' USING ERRCODE='42501';
        END IF;
    ELSIF command IN ('context','store','complete') THEN
        IF (proof->>'worker')::boolean IS DISTINCT FROM true THEN
            RAISE EXCEPTION 'Signed analysis worker authority is required' USING ERRCODE='42501';
        END IF;
    ELSE RAISE EXCEPTION 'Unknown analysis command' USING ERRCODE='42501'; END IF;
    identity:=lodge_private.network_analysis_identity(saved.projection_id,saved.principal_kind,
        saved.principal_id,saved.operation,saved.embed);
    IF command='owner' THEN
        IF identity IS NULL THEN RAISE EXCEPTION 'Analysis owner is unavailable' USING ERRCODE='42501'; END IF;
        RETURN jsonb_build_object('current',identity IS NOT DISTINCT FROM saved.identity);
    END IF;
    IF identity IS NULL OR identity IS DISTINCT FROM saved.identity THEN
        IF command IN ('read','communities','types') THEN RETURN NULL; END IF;
        RAISE EXCEPTION 'Analysis access changed' USING ERRCODE='42501';
    END IF;
    IF command='context' THEN
        IF job.status NOT IN ('queued','running') OR job.cancel_requested_at IS NOT NULL THEN
            RAISE EXCEPTION 'Analysis is no longer runnable' USING ERRCODE='42501';
        END IF;
        UPDATE lodge_private.network_analysis_receipts SET claimed=true WHERE request_id=job.id;
        RETURN jsonb_build_object('principal_kind',saved.principal_kind,'principal_id',saved.principal_id,
            'operation',saved.operation,'embed',saved.embed,'generation',saved.generation);
    END IF;
    IF command IN ('store','complete') THEN
        IF job.status<>'running' OR job.cancel_requested_at IS NOT NULL OR saved.summary IS NOT NULL
          OR (proof->>'generation')::uuid IS DISTINCT FROM saved.generation OR p_data IS NULL
          OR encode(public.digest(convert_to(p_data,'UTF8'),'sha256'),'hex') IS DISTINCT FROM proof->>'data_sha256' THEN
            RAISE EXCEPTION 'Analysis publication authority changed' USING ERRCODE='42501';
        END IF;
        data:=p_data::jsonb;
        IF command='store' THEN
            IF jsonb_typeof(data)<>'array' OR jsonb_array_length(data)>1000 OR octet_length(p_data)>2000000 THEN
                RAISE EXCEPTION 'Analysis batch is too large' USING ERRCODE='22023';
            END IF;
            IF EXISTS(SELECT 1 FROM jsonb_array_elements(data) row
                WHERE row-ARRAY['entity_id','degree','in_degree','out_degree','pagerank','betweenness','community']<>'{}'::jsonb) THEN
                RAISE EXCEPTION 'Unexpected analysis metric' USING ERRCODE='22023';
            END IF;
            IF EXISTS(SELECT 1 FROM jsonb_array_elements(data) metric WHERE NOT EXISTS(
                SELECT 1 FROM public.network_graph_projection_nodes n WHERE n.projection_id=job.projection_id
                  AND n.entity_id=(metric->>'entity_id')::uuid)) THEN
                RAISE EXCEPTION 'Analysis metric belongs to another projection' USING ERRCODE='42501';
            END IF;
            INSERT INTO lodge_private.network_analysis_metrics
            SELECT job.id,metric.* FROM jsonb_to_recordset(data) metric(entity_id uuid,degree bigint,
                in_degree bigint,out_degree bigint,pagerank float8,betweenness float8,community bigint)
            ON CONFLICT(request_id,entity_id) DO UPDATE SET degree=EXCLUDED.degree,in_degree=EXCLUDED.in_degree,
                out_degree=EXCLUDED.out_degree,pagerank=EXCLUDED.pagerank,betweenness=EXCLUDED.betweenness,
                community=EXCLUDED.community;
        ELSE
            SELECT count(*) INTO rows_count FROM lodge_private.network_analysis_metrics WHERE request_id=job.id;
            IF jsonb_typeof(data)<>'object' OR (data->>'entities')::bigint IS DISTINCT FROM rows_count
                OR (data->>'relationships')::bigint IS NULL OR (data->>'relationships')::bigint<0
                OR jsonb_typeof(data->'community_sizes') IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Analysis summary is incomplete' USING ERRCODE='22023';
            END IF;
            FOREACH label IN ARRAY ARRAY['type_counts','relationship_type_counts'] LOOP
                counts:=coalesce(data->label,'{}'::jsonb);
                expected:=CASE label WHEN 'type_counts' THEN rows_count ELSE (data->>'relationships')::bigint END;
                IF jsonb_typeof(counts)<>'object' OR EXISTS(SELECT 1 FROM jsonb_each(counts) item
                    WHERE jsonb_typeof(item.value)<>'number' OR item.value::text !~ '^[0-9]+$') THEN
                    RAISE EXCEPTION 'Invalid analysis type counts' USING ERRCODE='22023';
                END IF;
                IF data ? label AND (SELECT coalesce(sum(value::bigint),0) FROM jsonb_each_text(counts))<>expected THEN
                    RAISE EXCEPTION 'Analysis type coverage is incomplete' USING ERRCODE='22023';
                END IF;
            END LOOP;
            INSERT INTO lodge_private.network_analysis_types
            SELECT job.id,'entity',key,value::bigint FROM jsonb_each_text(coalesce(data->'type_counts','{}'::jsonb))
            UNION ALL SELECT job.id,'relationship',key,value::bigint FROM jsonb_each_text(coalesce(data->'relationship_type_counts','{}'::jsonb));
            INSERT INTO lodge_private.network_analysis_communities
            SELECT job.id,community,count(*) FROM lodge_private.network_analysis_metrics
                WHERE request_id=job.id GROUP BY community;
            IF EXISTS(SELECT 1 FROM (SELECT community,size FROM lodge_private.network_analysis_communities
                WHERE request_id=job.id) saved_sizes FULL JOIN
                jsonb_to_recordset(data->'community_sizes') provided(id bigint,size bigint)
                ON provided.id=saved_sizes.community WHERE provided.size IS DISTINCT FROM saved_sizes.size)
                OR jsonb_array_length(data->'community_sizes')<>(SELECT count(*) FROM lodge_private.network_analysis_communities WHERE request_id=job.id) THEN
                RAISE EXCEPTION 'Analysis community coverage is incomplete' USING ERRCODE='22023';
            END IF;
            SELECT count(*) INTO communities_count FROM lodge_private.network_analysis_communities WHERE request_id=job.id;
            UPDATE lodge_private.network_analysis_receipts SET summary=jsonb_build_object('entities',rows_count,
                'relationships',(data->>'relationships')::bigint,'communities_total',communities_count,
                'entity_types_total',(SELECT count(*) FROM lodge_private.network_analysis_types WHERE request_id=job.id AND kind='entity'),
                'relationship_types_total',(SELECT count(*) FROM lodge_private.network_analysis_types WHERE request_id=job.id AND kind='relationship')) WHERE request_id=job.id;
        END IF;
        RETURN '{}'::jsonb;
    END IF;
    IF job.status<>'succeeded' OR job.cancel_requested_at IS NOT NULL OR saved.summary IS NULL THEN RETURN NULL; END IF;
    IF command IN ('communities','types') THEN
        IF (proof->>'offset')::integer IS NULL OR (proof->>'offset')::integer<0
            OR (proof->>'limit')::integer IS NULL OR (proof->>'limit')::integer NOT BETWEEN 1 AND 1000 THEN
            RAISE EXCEPTION 'Invalid analysis page' USING ERRCODE='22023';
        END IF;
        IF command='types' THEN
            IF proof->>'type_kind' IS NULL OR proof->>'type_kind' NOT IN ('entity','relationship') THEN
                RAISE EXCEPTION 'Invalid analysis type page' USING ERRCODE='22023';
            END IF;
            SELECT coalesce(jsonb_object_agg(name,size),'{}'::jsonb) INTO output
                FROM (SELECT name,size FROM lodge_private.network_analysis_types
                    WHERE request_id=job.id AND kind=proof->>'type_kind' ORDER BY size DESC,name
                    LIMIT (proof->>'limit')::integer OFFSET (proof->>'offset')::integer) page;
            expected:=(saved.summary->>CASE proof->>'type_kind' WHEN 'entity' THEN 'entity_types_total' ELSE 'relationship_types_total' END)::bigint;
            RETURN jsonb_build_object('items',output,'total',expected,'has_more',
                (proof->>'offset')::bigint+(SELECT count(*) FROM jsonb_object_keys(output))<expected);
        END IF;
        SELECT coalesce(jsonb_agg(jsonb_build_object('id',community,'size',size) ORDER BY size DESC,community),'[]'::jsonb)
            INTO output FROM (SELECT community,size FROM lodge_private.network_analysis_communities
                WHERE request_id=job.id ORDER BY size DESC,community LIMIT (proof->>'limit')::integer OFFSET (proof->>'offset')::integer) page;
        RETURN jsonb_build_object('items',output,'total',saved.summary->'communities_total',
            'has_more',(proof->>'offset')::bigint+jsonb_array_length(output)<(saved.summary->>'communities_total')::bigint);
    END IF;
    IF p_data IS NULL OR encode(public.digest(convert_to(p_data,'UTF8'),'sha256'),'hex') IS DISTINCT FROM proof->>'data_sha256' THEN
        RAISE EXCEPTION 'Analysis selection is not signed' USING ERRCODE='42501';
    END IF;
    data:=p_data::jsonb;
    IF jsonb_typeof(data) IS DISTINCT FROM 'array' OR jsonb_array_length(data)>5000 THEN
        RAISE EXCEPTION 'Analysis selection is too large' USING ERRCODE='22023';
    END IF;
    SELECT coalesce(jsonb_agg(to_jsonb(metric)-'request_id' ORDER BY entity_id),'[]'::jsonb) INTO output
        FROM lodge_private.network_analysis_metrics metric WHERE request_id=job.id
          AND entity_id=ANY(ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(data)));
    RETURN jsonb_build_object('summary',saved.summary,'metrics',output);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_network_analysis_command(text,text,text) FROM PUBLIC;
