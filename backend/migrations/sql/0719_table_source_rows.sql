-- Only the canonical reader can issue this assertion over bytes it obtained
-- from the admitted immutable source manifest. Existing authenticated tables
-- can never use the unsigned-row path to discard their operation sources.
CREATE FUNCTION lodge_attest_table_source_rows(p_payload text,p_signature text,p_rows text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; source public.data_tables%ROWTYPE; project uuid; source_id uuid;
    logical_id uuid; columns text[]; physical_columns text[]; row jsonb; fields jsonb;
    secret bytea; requirement uuid; sources jsonb; payload text; result jsonb:='[]'::jsonb;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:table-source-rows');
    project:=(claim->>'project')::uuid; source_id:=(claim->>'source')::uuid;
    columns:=ARRAY(SELECT jsonb_array_elements_text(claim->'columns'));
    physical_columns:=ARRAY(SELECT jsonb_array_elements_text(claim->'physical_columns'));
    IF claim->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR claim->>'actor' IS DISTINCT FROM current_setting('lodge.principal_id',true)
        OR claim->>'principal_kind' IS DISTINCT FROM current_setting('lodge.principal_kind',true)
        OR claim->>'tenant' IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
        OR claim->>'rows_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_rows,'UTF8'),'sha256'),'hex')
        OR jsonb_typeof(p_rows::jsonb) IS DISTINCT FROM 'array'
        OR jsonb_array_length(p_rows::jsonb)>4096 OR '__lodge_access_sources'=ANY(physical_columns)
        OR cardinality(physical_columns)<>(SELECT count(DISTINCT name) FROM unnest(physical_columns) name) THEN
        RAISE EXCEPTION 'Exact persisted source row evidence required' USING ERRCODE='42501';
    END IF;
    PERFORM lodge_private.table_selection_admit(project,source_id,claim->>'operation',columns);
    SELECT * INTO source FROM public.data_tables WHERE id=source_id AND project_id=project;
    logical_id:=lodge_private.logical_access_target(project,'datatable',source_id);
    IF claim->>'manifest' IS DISTINCT FROM lodge_private.table_selection_snapshot(source_id)
        OR claim->>'head' IS DISTINCT FROM source.live_transaction_id::text
        OR EXISTS(SELECT 1 FROM jsonb_array_elements(source.columns::jsonb) c
            WHERE c->>'name'='__lodge_access_sources')
        OR EXISTS(SELECT 1 FROM lodge_private.table_row_rule_targets r
            WHERE r.project_id=project AND r.table_id=source_id)
        OR EXISTS(SELECT 1 FROM public.access_rules r WHERE r.project_id=project AND r.enabled
            AND r.kind='classification' AND r.definition->>'target'='table_rows'
            AND r.definition->>'table_id'=logical_id::text) THEN
        RAISE EXCEPTION 'Authenticated or classified sources require their stored row evidence' USING ERRCODE='42501';
    END IF;
    IF jsonb_array_length(p_rows::jsonb)=0 THEN RETURN result; END IF;
    INSERT INTO lodge_private.table_row_signing_keys(project_id,secret)
        VALUES(project,public.gen_random_bytes(32)) ON CONFLICT DO NOTHING;
    SELECT k.secret INTO secret FROM lodge_private.table_row_signing_keys k WHERE k.project_id=project;
    FOR row IN SELECT value FROM jsonb_array_elements(p_rows::jsonb) LOOP
        fields:=row->'fields'; requirement:=(row->>'tuple')::uuid;
        IF jsonb_typeof(fields) IS DISTINCT FROM 'array'
            OR lodge_private.table_row_data(fields) IS DISTINCT FROM convert_to(row->>'data','UTF8')
            OR jsonb_array_length(fields)<>(SELECT count(DISTINCT value->>0) FROM jsonb_array_elements(fields))
            OR ARRAY(SELECT value->>0 FROM jsonb_array_elements(fields) ORDER BY (value->>0) COLLATE "C")
                IS DISTINCT FROM ARRAY(SELECT name FROM unnest(physical_columns) name
                    WHERE name<>'__lodge_access_tuple' ORDER BY name COLLATE "C")
            OR (requirement IS NOT NULL AND (NOT EXISTS(SELECT 1 FROM public.access_tuples t
                    WHERE t.project_id=project AND t.id=requirement)
                OR NOT EXISTS(SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project
                    AND v.tuple_id=requirement AND v.principal_kind=current_setting('lodge.principal_kind',true)
                    AND v.principal_id=current_setting('lodge.principal_id',true)))) THEN
            RAISE EXCEPTION 'Complete admitted legacy row values required' USING ERRCODE='42501';
        END IF;
        sources:=CASE WHEN requirement IS NULL THEN '{}'::jsonb ELSE
            jsonb_build_object('read',jsonb_build_object('legacy',requirement)) END;
        payload:=lodge_private.table_canonical_json(jsonb_build_object('version',1,'project',project,
            'table',logical_id,'data',encode(public.digest(convert_to(row->>'data','UTF8'),'sha256'),'hex'),
            'sources',sources));
        result:=result||jsonb_build_array(lodge_private.table_canonical_json(jsonb_build_object('version',1,
            'sources',sources,'mac',encode(public.hmac(convert_to(payload,'UTF8'),secret,'sha256'),'hex'))));
    END LOOP;
    RETURN result;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_attest_table_source_rows(text,text,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_attest_table_source_rows(text,text,text) TO lodge_app;
END IF; END $grant$;
