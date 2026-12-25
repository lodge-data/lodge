-- Typed row values contain no JSON numbers other than fixed format tags.
-- Canonical text must match the worker's lossless JSON before a MAC is minted.
DO $verify_current_rows$
DECLARE definition text; before text;
BEGIN
    definition:=pg_get_functiondef('lodge_table_row_provenance_valid(uuid,uuid,jsonb)'::regprocedure);
    before:=definition;
    definition:=replace(definition,'IF NOT EXISTS (
        SELECT 1 FROM public.data_tables',
        'IF NOT lodge_private.transfer_principal_current(p_project) OR NOT EXISTS (
        SELECT 1 FROM public.data_tables');
    IF before=definition THEN RAISE EXCEPTION 'Stored row reader inventory changed'; END IF;
    before:=definition;
    definition:=replace(definition,'THEN RETURN false; END IF;
    END LOOP;', 'THEN RETURN false; END IF;
        IF EXISTS(SELECT 1 FROM jsonb_each(payload->''sources'') op
            CROSS JOIN LATERAL jsonb_each_text(op.value) requirement WHERE NOT EXISTS(
                SELECT 1 FROM public.access_tuples t
                WHERE t.project_id=p_project AND t.id=requirement.value::uuid)) THEN
            RETURN false;
        END IF;
    END LOOP;');
    IF before=definition THEN RAISE EXCEPTION 'Stored row tuple inventory changed'; END IF;
    EXECUTE definition;
END
$verify_current_rows$;

CREATE FUNCTION lodge_private.table_canonical_json(p_value jsonb) RETURNS text
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    CASE jsonb_typeof(p_value)
    WHEN 'object' THEN RETURN '{'||coalesce((SELECT string_agg(to_jsonb(key)::text||':'||
        lodge_private.table_canonical_json(value),',' ORDER BY key COLLATE "C")
        FROM jsonb_each(p_value)),'')||'}';
    WHEN 'array' THEN RETURN '['||coalesce((SELECT string_agg(
        lodge_private.table_canonical_json(value),',' ORDER BY ordinal)
        FROM jsonb_array_elements(p_value) WITH ORDINALITY item(value,ordinal)),'')||']';
    ELSE RETURN p_value::text;
    END CASE;
END
$fn$;

-- Keep cell JSON as authenticated UTF-8 bytes. Parsing a nested cell through
-- jsonb would reject valid Parquet strings containing a NUL character.
CREATE FUNCTION lodge_private.table_row_data(p_fields jsonb) RETURNS bytea
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT convert_to('["object",[','UTF8')||coalesce(string_agg(
        convert_to('['||to_jsonb(value->>0)::text||',','UTF8')||decode(value->>1,'base64')||convert_to(']','UTF8'),
        convert_to(',','UTF8') ORDER BY (value->>0) COLLATE "C"),''::bytea)||convert_to(']]','UTF8')
    FROM jsonb_array_elements(p_fields)
$fn$;

CREATE FUNCTION lodge_private.table_selection_snapshot(p_table uuid) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(jsonb_build_object(
        'source',lodge_private.table_row_source_snapshot(t.id),
        'transaction',(SELECT to_jsonb(tx) FROM public.data_table_transactions tx
            WHERE tx.id=t.live_transaction_id),'logical',i.logical_asset_id)::text,'sha256'),'hex')
    FROM public.data_tables t LEFT JOIN lodge_private.asset_access_instances i
        ON i.project_id=t.project_id AND i.asset_kind='datatable' AND i.asset_id=t.id WHERE t.id=p_table
$fn$;

CREATE FUNCTION lodge_private.table_selection_admit(p_project uuid,p_table uuid,
    p_operation text,p_columns text[]) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source public.data_tables%ROWTYPE; logical_id uuid; marking uuid;
BEGIN
    IF p_operation NOT IN ('read','write','export','agent','aggregate','embed') OR p_columns IS NULL
        OR cardinality(p_columns)=0 OR cardinality(p_columns)>4096
        OR cardinality(p_columns)<>(SELECT count(DISTINCT name) FROM unnest(p_columns) name)
        OR EXISTS(SELECT 1 FROM unnest(p_columns) name WHERE name IN (%INTERNAL_TABLE_COLUMNS%)) THEN
        RAISE EXCEPTION 'Exact public table selection required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    SELECT * INTO source FROM public.data_tables WHERE id=p_table AND project_id=p_project FOR SHARE NOWAIT;
    IF source.id IS NULL OR NOT lodge_private.transfer_principal_current(p_project) THEN
        RAISE EXCEPTION 'Current table reader required' USING ERRCODE='42501';
    END IF;
    logical_id:=lodge_private.logical_access_target(p_project,'datatable',p_table);
    PERFORM public.lodge_admitted_tuple_evidence(p_project,'datatable',p_table,p_operation,
        ARRAY(SELECT lower(name) FROM unnest(p_columns) name));
    PERFORM lodge_private.assert_complete_access_operations(p_project,'datatable',p_table,
        ARRAY(SELECT lower(name) FROM unnest(p_columns) name));
    IF EXISTS(SELECT 1 FROM unnest(p_columns) name WHERE NOT EXISTS(
        SELECT 1 FROM jsonb_array_elements(source.columns::jsonb) c WHERE c->>'name'=name))
        OR EXISTS(SELECT 1 FROM public.access_rules r WHERE r.project_id=p_project
            AND r.enabled AND r.kind='classification' AND r.definition->>'target'='table_rows'
            AND r.definition->>'table_id'=logical_id::text AND NOT EXISTS(
                SELECT 1 FROM lodge_private.table_row_rule_targets applied WHERE applied.project_id=p_project
                    AND applied.table_id=p_table AND applied.rule_id=r.id AND applied.applied_version=r.version
                    AND applied.transaction_id=source.live_transaction_id)) THEN
        RAISE EXCEPTION 'Selected table columns or row classification changed' USING ERRCODE='55000';
    END IF;
    FOR marking IN SELECT unnest(lodge_private.canonical_marking_ids(p_project,ARRAY(
        SELECT DISTINCT marks.value::uuid FROM jsonb_array_elements(source.columns::jsonb) c
        CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(c->'access_markings','[]'::jsonb)) marks(value)
        WHERE c->>'name'=ANY(p_columns))))
    LOOP
        IF NOT EXISTS(SELECT 1 FROM public.lodge_principal_cleared_markings(p_project) id WHERE id=marking) THEN
            RAISE EXCEPTION 'Selected column marking is unavailable' USING ERRCODE='42501';
        END IF;
    END LOOP;
END
$fn$;

-- Preserve opaque non-read floors without demanding their grants for an ordinary
-- read. Only the requested operation is admitted; every operation is retained.
CREATE FUNCTION lodge_private.table_selection_floor(p_project uuid,p_table uuid,
    p_operation text,p_columns text[]) RETURNS uuid[]
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE logical_id uuid:=lodge_private.logical_access_target(p_project,'datatable',p_table);
    result uuid[]; markings uuid[]; marking_tuple uuid;
BEGIN
    SELECT coalesce(array_agg(DISTINCT id) FILTER(WHERE id IS NOT NULL),'{}'::uuid[]) INTO result FROM (
        SELECT access_tuple_id AS id FROM public.data_tables WHERE id=p_table AND p_operation='read'
        UNION SELECT access_tuple_id FROM public.access_column_requirements WHERE project_id=p_project
            AND datatable_id=p_table AND p_operation='read' AND column_name IN(SELECT lower(name) FROM unnest(p_columns) name)
        UNION SELECT tuple_id FROM lodge_private.operation_rule_contributions WHERE project_id=p_project
            AND target_kind='datatable' AND target_id=logical_id AND operation=p_operation
            AND (property_name='' OR property_name IN(SELECT lower(name) FROM unnest(p_columns) name))
    ) requirements;
    IF p_operation='read' THEN
        SELECT coalesce(array_agg(DISTINCT mark.value::uuid),'{}'::uuid[]) INTO markings
            FROM public.data_tables t CROSS JOIN LATERAL jsonb_array_elements(t.columns::jsonb) c
            CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(c->'access_markings','[]'::jsonb)) mark(value)
            WHERE t.id=p_table AND c->>'name'=ANY(p_columns);
        IF cardinality(markings)>0 THEN
            marking_tuple:=public.lodge_intern_access_tuple(p_project,'[]'::jsonb,
                lodge_private.canonical_marking_ids(p_project,markings));
            result:=array_append(result,marking_tuple);
        END IF;
    END IF;
    RETURN result;
END
$fn$;

CREATE FUNCTION lodge_table_selection_head(p_project uuid,p_table uuid,p_operation text,p_columns text[])
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE floors jsonb:='{}'::jsonb; op text;
BEGIN
    PERFORM lodge_private.table_selection_admit(p_project,p_table,p_operation,p_columns);
    FOR op IN SELECT unnest(ARRAY['read','write','export','embed','agent','aggregate']) LOOP
        floors:=floors||jsonb_build_object(op,lodge_private.table_selection_floor(p_project,p_table,op,p_columns));
    END LOOP;
    RETURN jsonb_build_object('manifest',lodge_private.table_selection_snapshot(p_table),
        'logical_id',lodge_private.logical_access_target(p_project,'datatable',p_table),
        'transaction',pg_current_xact_id()::text,
        'operation_floors',floors);
END
$fn$;

-- Metadata stays attached to its original level. A protected selected column
-- must not hide unrelated cells by becoming a whole-row requirement.
CREATE FUNCTION lodge_private.inherit_table_selection(p_project uuid,p_source uuid,
    p_target uuid,p_columns text[]) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source public.data_tables%ROWTYPE; logical_source uuid; logical_target uuid;
    field record; required uuid; source_required uuid;
BEGIN
    SELECT * INTO source FROM public.data_tables WHERE project_id=p_project AND id=p_source;
    logical_source:=lodge_private.logical_access_target(p_project,'datatable',p_source);
    logical_target:=lodge_private.logical_access_target(p_project,'datatable',p_target);
    IF source.access_tuple_id IS NOT NULL THEN
        INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,
            source_kind,source_id,tuple_id)
        VALUES(source.tenant_id,p_project,'datatable',logical_target,'lineage',p_source,source.access_tuple_id)
        ON CONFLICT(project_id,target_kind,target_id,property_name,source_kind,source_id)
        DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(p_project,
            ARRAY[access_requirement_contributions.tuple_id,EXCLUDED.tuple_id]);
        PERFORM public.lodge_recompute_access_requirement(p_project,'datatable',logical_target);
    END IF;
    FOR field IN SELECT name FROM unnest(p_columns) name LOOP
        SELECT public.lodge_combine_access_tuples(p_project,array_agg(id)) INTO source_required FROM (
            SELECT access_tuple_id id FROM public.access_column_requirements WHERE project_id=p_project
                AND datatable_id=p_source AND column_name=lower(field.name)
            UNION SELECT public.lodge_intern_access_tuple(p_project,'[]'::jsonb,
                lodge_private.canonical_marking_ids(p_project,array_agg(mark.value::uuid)))
                FROM jsonb_array_elements(source.columns::jsonb) c
                CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(c->'access_markings','[]'::jsonb)) mark(value)
                WHERE c->>'name'=field.name HAVING count(*)>0
        ) requirements;
        IF source_required IS NULL THEN CONTINUE; END IF;
        SELECT public.lodge_combine_access_tuples(p_project,array_agg(tuple_id)) INTO required
            FROM public.access_requirement_contributions WHERE project_id=p_project
                AND target_kind='datatable' AND target_id=logical_target AND property_name=lower(field.name)
                AND source_kind='lineage' AND source_id=p_source;
        required:=public.lodge_combine_access_tuples(p_project,ARRAY[required,source_required]);
        PERFORM lodge_private.set_access_field_contribution(p_project,'lineage',p_source,
            'datatable',logical_target,field.name,required);
    END LOOP;
    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
        operation,property_name,source_kind,source_id,tuple_id)
    SELECT p_project,'datatable',logical_target,operation,property_name,'lineage',p_source,
        public.lodge_combine_access_tuples(p_project,array_agg(tuple_id))
    FROM lodge_private.operation_rule_contributions WHERE project_id=p_project
        AND target_kind='datatable' AND target_id=logical_source
        AND (property_name='' OR property_name IN(SELECT lower(name) FROM unnest(p_columns) name))
    GROUP BY operation,property_name
    ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
    DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(p_project,
        ARRAY[operation_rule_contributions.tuple_id,EXCLUDED.tuple_id]);
END
$fn$;

CREATE FUNCTION lodge_sign_table_destination_rows(p_payload text,p_signature text,p_rows text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; rows jsonb; row jsonb; fields jsonb; source_payload jsonb;
    source public.data_tables%ROWTYPE; destination public.data_tables%ROWTYPE; secret bytea;
    project uuid; source_id uuid; destination_id uuid; logical_source uuid; logical_destination uuid;
    columns text[]; operation text; op text; contribution record; requirement uuid; required uuid[];
    source_sources jsonb; destination_sources jsonb; read_tuple uuid; row_floor uuid;
    destination_payload text; provenance text; result jsonb:='[]'::jsonb; expected jsonb;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:table-destination-rows');
    project:=(claim->>'project')::uuid; source_id:=(claim->>'source')::uuid;
    destination_id:=(claim->>'destination')::uuid; operation:=claim->>'operation';
    columns:=ARRAY(SELECT jsonb_array_elements_text(claim->'columns'));
    IF claim->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR claim->>'actor' IS DISTINCT FROM current_setting('lodge.principal_id',true)
        OR claim->>'principal_kind' IS DISTINCT FROM current_setting('lodge.principal_kind',true)
        OR claim->>'tenant' IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')
        OR claim->>'rows_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_rows,'UTF8'),'sha256'),'hex')
        OR octet_length(p_rows)>8388608 OR operation IS DISTINCT FROM 'export' OR source_id=destination_id THEN
        RAISE EXCEPTION 'Exact current table copy admission required' USING ERRCODE='42501';
    END IF;
    rows:=p_rows::jsonb;
    IF jsonb_typeof(rows) IS DISTINCT FROM 'array' OR jsonb_array_length(rows)>4096 THEN
        RAISE EXCEPTION 'Bounded complete table rows required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(project::text,1963));
    PERFORM lodge_private.table_selection_admit(project,source_id,operation,columns);
    SELECT * INTO source FROM public.data_tables WHERE id=source_id AND project_id=project;
    SELECT * INTO destination FROM public.data_tables WHERE id=destination_id AND project_id=project FOR UPDATE;
    IF claim->>'manifest' IS DISTINCT FROM lodge_private.table_selection_snapshot(source_id)
        OR claim->>'head' IS DISTINCT FROM source.live_transaction_id::text
        OR destination.id IS NULL OR destination.tenant_id IS DISTINCT FROM source.tenant_id
        OR destination.live_transaction_id IS NOT NULL OR destination.archived_parquet_key IS NOT NULL
        OR destination.row_count<>0 OR claim->>'destination_branch' IS DISTINCT FROM destination.project_branch_id::text
        OR NOT lodge_private.history_caller_can_read(project,destination.tenant_id,destination.access_tuple_id) THEN
        RAISE EXCEPTION 'Source or destination table changed' USING ERRCODE='42501';
    END IF;
    logical_source:=lodge_private.logical_access_target(project,'datatable',source_id);
    logical_destination:=lodge_private.logical_access_target(project,'datatable',destination_id);
    SELECT k.secret INTO secret FROM lodge_private.table_row_signing_keys k WHERE project_id=project;
    IF secret IS NULL AND jsonb_array_length(rows)>0 THEN
        RAISE EXCEPTION 'Authenticated source rows required' USING ERRCODE='42501';
    END IF;
    FOR row IN SELECT value FROM jsonb_array_elements(rows) LOOP
        fields:=row->'source_fields';
        source_payload:=(row->>'source_payload')::jsonb;
        IF source_payload->>'project' IS DISTINCT FROM project::text
            OR source_payload->>'table' IS DISTINCT FROM logical_source::text
            OR source_payload->>'version' IS DISTINCT FROM '1'
            OR source_payload->>'data' IS DISTINCT FROM encode(public.digest(convert_to(row->>'source_data','UTF8'),'sha256'),'hex')
            OR row->>'source_mac' !~ '^[0-9a-f]{64}$'
            OR public.hmac(convert_to(row->>'source_payload','UTF8'),secret,'sha256')
                IS DISTINCT FROM decode(row->>'source_mac','hex')
            OR jsonb_typeof(fields) IS DISTINCT FROM 'array'
            OR lodge_private.table_row_data(fields) IS DISTINCT FROM convert_to(row->>'source_data','UTF8')
            OR jsonb_array_length(fields)<>(SELECT count(DISTINCT value->>0) FROM jsonb_array_elements(fields)) THEN
            RAISE EXCEPTION 'Source row payload does not match its authentication' USING ERRCODE='42501';
        END IF;
        SELECT coalesce(jsonb_agg(value),'[]'::jsonb) INTO expected
            FROM jsonb_array_elements(fields) WHERE value->>0=ANY(columns) OR value->>0='__row_id';
        IF convert_to(row->>'destination_data','UTF8') IS DISTINCT FROM lodge_private.table_row_data(expected)
            OR cardinality(columns)<>(SELECT count(*) FROM jsonb_array_elements(expected) WHERE value->>0<>'__row_id') THEN
            RAISE EXCEPTION 'Destination row differs from selected source values' USING ERRCODE='42501';
        END IF;
        source_sources:=source_payload->'sources'; destination_sources:='{}'::jsonb; read_tuple:=NULL;
        IF jsonb_typeof(source_sources) IS DISTINCT FROM 'object' THEN RAISE EXCEPTION 'Complete row sources required' USING ERRCODE='42501'; END IF;
        FOR op IN SELECT unnest(ARRAY['read','write','export','embed','agent','aggregate']) LOOP
            required:='{}'::uuid[];
            FOR contribution IN SELECT * FROM jsonb_each_text(coalesce(source_sources->op,'{}'::jsonb)) LOOP
                requirement:=contribution.value::uuid;
                IF NOT EXISTS(SELECT 1 FROM public.access_tuples t WHERE t.id=requirement AND t.project_id=project) THEN
                    RAISE EXCEPTION 'Row requirement belongs to another project' USING ERRCODE='42501';
                END IF;
                required:=array_append(required,requirement);
            END LOOP;
            IF op IN ('read',operation) AND EXISTS(SELECT 1 FROM unnest(required) id WHERE NOT EXISTS(
                SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project AND v.tuple_id=id
                    AND v.principal_kind=current_setting('lodge.principal_kind',true)
                    AND v.principal_id=current_setting('lodge.principal_id',true))) THEN
                RAISE EXCEPTION 'Selected row is unavailable for this operation' USING ERRCODE='42501';
            END IF;
            row_floor:=public.lodge_combine_access_tuples(project,required);
            IF op='read' THEN read_tuple:=row_floor; END IF;
            IF row_floor IS NOT NULL THEN destination_sources:=destination_sources||jsonb_build_object(op,
                jsonb_build_object('lineage:'||source_id::text,row_floor)); END IF;
        END LOOP;
        destination_payload:=lodge_private.table_canonical_json(jsonb_build_object('version',1,
            'project',project,'table',logical_destination,'sources',destination_sources,
            'data',encode(public.digest(convert_to(row->>'destination_data','UTF8'),'sha256'),'hex')));
        provenance:=lodge_private.table_canonical_json(jsonb_build_object('version',1,'sources',destination_sources,
            'mac',encode(public.hmac(convert_to(destination_payload,'UTF8'),secret,'sha256'),'hex')));
        result:=result||jsonb_build_array(jsonb_build_object('provenance',provenance,'tuple',read_tuple));
    END LOOP;
    PERFORM lodge_private.inherit_table_selection(project,source_id,destination_id,columns);
    RETURN result;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_sign_table_destination_rows(text,text,text),
    lodge_table_selection_head(uuid,uuid,text,text[]) FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_sign_table_destination_rows(text,text,text),
        lodge_table_selection_head(uuid,uuid,text,text[]) TO lodge_app;
END IF; END $grant$;

-- A table derived by arbitrary SQL cannot map output cells back to input cells,
-- so every requirement of every selected input becomes a whole-table lineage
-- requirement of the output: the table and selected-column floors computed here
-- from the source, plus the row floors the caller actually read. This receiver
-- only adds requirements to a destination the caller may write.
CREATE FUNCTION lodge_inherit_derived_table(p_project uuid,p_destination uuid,p_sources jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE item record; source public.data_tables%ROWTYPE; destination public.data_tables%ROWTYPE;
    logical_destination uuid; op text; columns text[]; supplied uuid[]; combined uuid;
BEGIN
    IF jsonb_typeof(p_sources) IS DISTINCT FROM 'array' OR NOT public.lodge_has_access_principal()
        OR NOT lodge_private.transfer_principal_current(p_project) THEN
        RAISE EXCEPTION 'Current derived table writer required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    SELECT * INTO destination FROM public.data_tables WHERE id=p_destination AND project_id=p_project FOR UPDATE;
    IF destination.id IS NULL OR destination.tenant_id IS DISTINCT FROM
        nullif(current_setting('lodge.tenant_id',true),'')::uuid THEN
        RAISE EXCEPTION 'Derived table destination unavailable' USING ERRCODE='42501';
    END IF;
    PERFORM public.lodge_admitted_tuple_evidence(p_project,'datatable',p_destination,'write');
    logical_destination:=lodge_private.logical_access_target(p_project,'datatable',p_destination);
    FOR item IN SELECT (value->>'source')::uuid AS id,value AS body FROM jsonb_array_elements(p_sources) LOOP
        SELECT * INTO source FROM public.data_tables WHERE id=item.id AND project_id=p_project;
        IF source.id IS NULL OR source.id=p_destination OR source.tenant_id IS DISTINCT FROM destination.tenant_id
            OR jsonb_typeof(item.body->'columns') IS DISTINCT FROM 'array'
            OR jsonb_typeof(item.body->'tuples') IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'Derived table source unavailable' USING ERRCODE='42501';
        END IF;
        columns:=ARRAY(SELECT jsonb_array_elements_text(item.body->'columns'));
        FOR op IN SELECT unnest(ARRAY['read','write','export','embed','agent','aggregate']) LOOP
            supplied:=ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(
                coalesce(item.body->'tuples'->op,'[]'::jsonb)) value);
            IF EXISTS(SELECT 1 FROM unnest(supplied) id WHERE NOT EXISTS(
                SELECT 1 FROM public.access_tuples t WHERE t.id=id AND t.project_id=p_project)) THEN
                RAISE EXCEPTION 'Derived input requirement belongs to another project' USING ERRCODE='42501';
            END IF;
            IF op IN ('read','agent') AND EXISTS(SELECT 1 FROM unnest(supplied) id WHERE NOT EXISTS(
                SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project AND v.tuple_id=id
                    AND v.principal_kind=current_setting('lodge.principal_kind',true)
                    AND v.principal_id=current_setting('lodge.principal_id',true))) THEN
                RAISE EXCEPTION 'Derived input requirement is unavailable' USING ERRCODE='42501';
            END IF;
            combined:=public.lodge_combine_access_tuples(p_project,
                lodge_private.table_selection_floor(p_project,source.id,op,columns)||supplied);
            IF combined IS NULL THEN CONTINUE; END IF;
            IF op='read' THEN
                INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,
                    target_id,source_kind,source_id,tuple_id)
                VALUES(destination.tenant_id,p_project,'datatable',logical_destination,'lineage',source.id,combined)
                ON CONFLICT(project_id,target_kind,target_id,property_name,source_kind,source_id)
                DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(p_project,
                    ARRAY[access_requirement_contributions.tuple_id,EXCLUDED.tuple_id]);
            ELSE
                INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
                    operation,property_name,source_kind,source_id,tuple_id)
                VALUES(p_project,'datatable',logical_destination,op,'','lineage',source.id,combined)
                ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
                DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(p_project,
                    ARRAY[operation_rule_contributions.tuple_id,EXCLUDED.tuple_id]);
            END IF;
        END LOOP;
    END LOOP;
    PERFORM public.lodge_recompute_access_requirement(p_project,'datatable',logical_destination);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_inherit_derived_table(uuid,uuid,jsonb) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_inherit_derived_table(uuid,uuid,jsonb) TO lodge_app;
END IF; END $grant$;
