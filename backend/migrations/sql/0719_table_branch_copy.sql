-- A branch fork preserves an already decided classification. It cannot apply
-- a new rule or manufacture evidence for rows the canonical writer changed.
CREATE FUNCTION lodge_attest_table_branch_copy(p_payload text,p_signature text,p_body text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE claim jsonb; body jsonb; project uuid; source public.data_tables%ROWTYPE;
    destination public.data_tables%ROWTYPE; logical_id uuid; system_copy boolean;
    selected text[]; source_manifest text; state lodge_private.table_copy_publications%ROWTYPE;
    done bigint; pair jsonb; original jsonb; copied jsonb; payload text; secret bytea;
    item jsonb; op record; requirement record; authenticated boolean; fields jsonb;
BEGIN
    claim:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:table-branch-copy');
    project:=(claim->>'project')::uuid; system_copy:=claim->>'principal_kind' IS NULL;
    IF claim->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
        OR claim->>'actor' IS DISTINCT FROM nullif(current_setting('lodge.principal_id',true),'')
        OR claim->>'principal_kind' IS DISTINCT FROM nullif(current_setting('lodge.principal_kind',true),'')
        OR (system_copy AND NOT lodge_private.table_copy_system_role())
        OR (NOT system_copy AND (NOT lodge_private.transfer_principal_current(project)
            OR claim->>'tenant' IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')))
        OR claim->>'body_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_body,'UTF8'),'sha256'),'hex')
        OR claim->>'source'=claim->>'destination' THEN
        RAISE EXCEPTION 'Exact current branch copy required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(project::text,1963));
    SELECT * INTO source FROM public.data_tables WHERE id=(claim->>'source')::uuid AND project_id=project FOR SHARE NOWAIT;
    SELECT * INTO destination FROM public.data_tables WHERE id=(claim->>'destination')::uuid AND project_id=project FOR SHARE NOWAIT;
    logical_id:=lodge_private.logical_access_target(project,'datatable',source.id);
    IF source.id IS NULL OR destination.id IS NULL OR NOT (%MAIN_OWNED_BRANCH_COPY_SOURCE%)
        OR source.tenant_id IS DISTINCT FROM destination.tenant_id
        OR source.tenant_id::text IS DISTINCT FROM claim->>'tenant'
        OR destination.project_branch_id::text IS DISTINCT FROM claim->>'branch'
        OR destination.columns::jsonb IS DISTINCT FROM source.columns::jsonb
        OR destination.storage_format IS DISTINCT FROM source.storage_format
        OR lodge_private.logical_access_target(project,'datatable',destination.id) IS DISTINCT FROM logical_id
        OR NOT EXISTS(SELECT 1 FROM public.project_branch_changes c JOIN public.project_branches b ON b.id=c.branch_id
            WHERE c.project_id=project AND c.resource_kind='datatable' AND c.resource_id=destination.id
                AND c.logical_resource_id=source.id AND c.branch_id=destination.project_branch_id
                AND c.change_type='updated' AND b.project_id=project AND b.status='active') THEN
        RAISE EXCEPTION 'Exact logical branch endpoints required' USING ERRCODE='42501';
    END IF;
    selected:=ARRAY(SELECT c->>'name' FROM jsonb_array_elements(source.columns::jsonb) c
        WHERE c->>'name' NOT IN (%INTERNAL_TABLE_COLUMNS%));
    PERFORM lodge_private.assert_complete_access_operations(project,'datatable',source.id,NULL);
    IF NOT system_copy THEN
        PERFORM public.lodge_admitted_tuple_evidence(project,'datatable',source.id,'read',NULL);
    END IF;
    IF EXISTS(SELECT 1 FROM public.access_rules r WHERE r.project_id=project AND r.enabled
        AND r.kind='classification' AND r.definition->>'target'='table_rows'
        AND r.definition->>'table_id'=logical_id::text AND NOT EXISTS(
            SELECT 1 FROM lodge_private.table_row_rule_targets applied WHERE applied.project_id=project
                AND applied.table_id=source.id AND applied.rule_id=r.id AND applied.applied_version=r.version
                AND applied.transaction_id=source.live_transaction_id)) THEN
        RAISE EXCEPTION 'Current source row classification required' USING ERRCODE='55000';
    END IF;
    source_manifest:=lodge_private.table_selection_snapshot(source.id);
    IF claim->>'operation'='begin' THEN
        IF destination.live_transaction_id IS NOT NULL OR destination.row_count<>0 THEN
            RAISE EXCEPTION 'Fresh branch snapshot required' USING ERRCODE='42501'; END IF;
        RETURN jsonb_build_object('source_manifest',source_manifest,'source_head',source.live_transaction_id);
    END IF;
    IF claim->>'operation'='publish' THEN
        IF claim->>'source_manifest' IS DISTINCT FROM source_manifest
            OR claim->>'source_head' IS DISTINCT FROM source.live_transaction_id::text
            OR (p_body::jsonb->'transaction'->>'row_count')::bigint IS DISTINCT FROM source.row_count THEN
            RAISE EXCEPTION 'Current complete branch publication required' USING ERRCODE='42501';
        END IF;
        RETURN to_jsonb(lodge_private.publish_table_snapshot(claim||jsonb_build_object(
            'branch_publication',true,'manifest',source_manifest,'head',source.live_transaction_id,
            'destination_branch',destination.project_branch_id,'columns',to_jsonb(selected)),p_body));
    END IF;
    body:=p_body::jsonb;
    IF claim->>'operation' IS DISTINCT FROM 'rows' OR claim->>'source_manifest' IS DISTINCT FROM source_manifest
        OR claim->>'source_head' IS DISTINCT FROM source.live_transaction_id::text
        OR claim->>'destination_head' IS DISTINCT FROM destination.live_transaction_id::text
        OR destination.row_count<>source.row_count OR destination.live_transaction_id IS NULL
        OR jsonb_typeof(body->'rows') IS DISTINCT FROM 'array' OR jsonb_array_length(body->'rows')>4096 THEN
        RAISE EXCEPTION 'Exact complete branch snapshot required' USING ERRCODE='42501';
    END IF;
    authenticated:=EXISTS(SELECT 1 FROM jsonb_array_elements(source.columns::jsonb) c WHERE c->>'name'='__lodge_access_sources');
    SELECT k.secret INTO secret FROM lodge_private.table_row_signing_keys k WHERE project_id=project;
    SELECT * INTO state FROM lodge_private.table_copy_publications
        WHERE transaction_id=pg_current_xact_id() AND target_id=destination.id FOR UPDATE;
    IF state.target_id IS NULL THEN
        RAISE EXCEPTION 'Admitted branch publication required before row proof' USING ERRCODE='42501';
    ELSE
        done:=(state.expected->>'branch_rows')::bigint;
        IF state.expected->>'branch_publication' IS DISTINCT FROM 'true'
            OR state.expected->>'complete' IS DISTINCT FROM 'false'
            OR state.source_id<>source.id OR state.source_manifest<>source_manifest
            OR state.actor<>coalesce(claim->>'actor','') OR state.principal_kind<>coalesce(claim->>'principal_kind','')
            OR state.expected->>'allocation' IS DISTINCT FROM claim->>'allocation'
            OR done IS DISTINCT FROM (claim->>'offset')::bigint THEN
            RAISE EXCEPTION 'Branch batch order or owner changed' USING ERRCODE='42501'; END IF;
    END IF;
    FOR pair IN SELECT value FROM jsonb_array_elements(body->'rows') LOOP
        original:=pair->'source'; copied:=pair->'destination'; fields:=original->'fields';
        IF original IS DISTINCT FROM copied OR jsonb_typeof(fields) IS DISTINCT FROM 'array'
            OR lodge_private.table_row_data(fields) IS DISTINCT FROM convert_to(original->>'data','UTF8')
            OR ARRAY(SELECT value->>0 FROM jsonb_array_elements(fields) ORDER BY (value->>0) COLLATE "C")
                IS DISTINCT FROM ARRAY(SELECT name FROM jsonb_array_elements_text(claim->'physical_columns') name
                    WHERE name NOT IN ('__lodge_access_tuple','__lodge_access_sources') ORDER BY name COLLATE "C") THEN
            RAISE EXCEPTION 'Branch row differs from complete stored source' USING ERRCODE='42501';
        END IF;
        IF authenticated THEN
            payload:=lodge_private.table_canonical_json(jsonb_build_object('version',1,'project',project,
                'table',logical_id,'data',encode(public.digest(convert_to(original->>'data','UTF8'),'sha256'),'hex'),
                'sources',original->'sources'));
            IF secret IS NULL OR original->>'mac' !~ '^[0-9a-f]{64}$'
                OR public.hmac(convert_to(payload,'UTF8'),secret,'sha256') IS DISTINCT FROM decode(original->>'mac','hex') THEN
                RAISE EXCEPTION 'Stored branch row authentication required' USING ERRCODE='42501'; END IF;
        ELSIF original->>'mac' IS NOT NULL OR original->'sources'<>'{}'::jsonb THEN
            RAISE EXCEPTION 'Unsigned branch cannot claim authenticated sources' USING ERRCODE='42501';
        END IF;
        FOR op IN SELECT * FROM jsonb_each(original->'sources') LOOP
            FOR requirement IN SELECT value::uuid AS id FROM jsonb_each_text(op.value) LOOP
                IF NOT EXISTS(SELECT 1 FROM public.access_tuples t WHERE t.project_id=project AND t.id=requirement.id)
                    OR (NOT system_copy AND op.key='read' AND NOT EXISTS(
                        SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=project AND v.tuple_id=requirement.id
                            AND v.principal_kind=claim->>'principal_kind' AND v.principal_id=claim->>'actor')) THEN
                    RAISE EXCEPTION 'Branch row source is unavailable' USING ERRCODE='42501'; END IF;
            END LOOP;
        END LOOP;
        IF original->>'tuple' IS NOT NULL AND (NOT EXISTS(SELECT 1 FROM public.access_tuples t
                WHERE t.project_id=project AND t.id=(original->>'tuple')::uuid)
            OR (NOT system_copy AND NOT EXISTS(SELECT 1 FROM public.principal_visible_tuples v
                WHERE v.project_id=project AND v.tuple_id=(original->>'tuple')::uuid
                    AND v.principal_kind=claim->>'principal_kind' AND v.principal_id=claim->>'actor'))) THEN
            RAISE EXCEPTION 'Complete visible legacy branch row required' USING ERRCODE='42501'; END IF;
        done:=done+1;
    END LOOP;
    UPDATE lodge_private.table_copy_publications SET expected=jsonb_set(expected,'{branch_rows}',to_jsonb(done))
        WHERE transaction_id=pg_current_xact_id() AND target_id=destination.id;
    IF (claim->>'final')::boolean THEN
        IF done<>source.row_count OR jsonb_typeof(body->'artifacts') IS DISTINCT FROM 'array'
            OR body->'artifacts' IS DISTINCT FROM state.expected->'artifacts'
            OR jsonb_array_length(body->'artifacts')=0 OR jsonb_array_length(body->'artifacts')<>(
                SELECT count(*) FROM lodge_private.table_storage_objects o WHERE o.allocation_id=(claim->>'allocation')::uuid) THEN
            RAISE EXCEPTION 'Complete branch population and outputs required' USING ERRCODE='42501'; END IF;
        FOR item IN SELECT value FROM jsonb_array_elements(body->'artifacts') LOOP
            IF NOT coalesce(item->>'sha256' ~ '^[0-9a-f]{64}$',false) OR NOT coalesce((item->>'size')::bigint>=0,false)
                OR NOT EXISTS(SELECT 1 FROM lodge_private.table_storage_objects o WHERE o.project_id=project
                    AND o.producer_table_id=destination.id AND o.object_key=item->>'key'
                    AND o.allocation_id=(claim->>'allocation')::uuid AND o.allocation_transaction=pg_current_xact_id()) THEN
                RAISE EXCEPTION 'Exact allocated branch outputs required' USING ERRCODE='42501'; END IF;
        END LOOP;
        INSERT INTO lodge_private.table_row_rule_targets(project_id,table_id,rule_id,applied_version,transaction_id)
            SELECT project,destination.id,r.id,r.version,destination.live_transaction_id FROM public.access_rules r
            WHERE r.project_id=project AND r.enabled AND r.kind='classification'
                AND r.definition->>'target'='table_rows' AND r.definition->>'table_id'=logical_id::text
            ON CONFLICT(project_id,table_id,rule_id) DO UPDATE SET applied_version=excluded.applied_version,
                transaction_id=excluded.transaction_id;
        INSERT INTO lodge_private.table_storage_references(project_id,object_key,source_relation,source_id,consumer_project_id)
            SELECT project,object_key,'data_tables',destination.id,project FROM lodge_private.table_storage_objects
                WHERE allocation_id=(claim->>'allocation')::uuid ON CONFLICT DO NOTHING;
        INSERT INTO lodge_private.table_storage_table_objects(project_id,table_id,object_key)
            SELECT project,destination.id,object_key FROM lodge_private.table_storage_objects
                WHERE allocation_id=(claim->>'allocation')::uuid ON CONFLICT DO NOTHING;
        UPDATE lodge_private.table_storage_objects SET cleanup_candidate=false WHERE allocation_id=(claim->>'allocation')::uuid;
        UPDATE lodge_private.table_copy_publications SET expected=jsonb_set(expected,'{complete}','true'::jsonb)
            WHERE transaction_id=pg_current_xact_id() AND target_id=destination.id;
    END IF;
    RETURN jsonb_build_object('verified',done);
END
$fn$;
CREATE FUNCTION lodge_private.table_branch_publication_current(
    p_receipt lodge_private.table_copy_publications) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source public.data_tables%ROWTYPE; destination public.data_tables%ROWTYPE; logical_id uuid;
BEGIN
    IF p_receipt.transaction_id<>pg_current_xact_id()
        OR p_receipt.actor IS DISTINCT FROM coalesce(current_setting('lodge.principal_id',true),'')
        OR p_receipt.principal_kind IS DISTINCT FROM coalesce(current_setting('lodge.principal_kind',true),'')
        OR (p_receipt.principal_kind='' AND NOT lodge_private.table_copy_system_role())
        OR (p_receipt.principal_kind<>'' AND NOT lodge_private.transfer_principal_current(p_receipt.project_id)) THEN
        RETURN false;
    END IF;
    SELECT * INTO source FROM public.data_tables WHERE id=p_receipt.source_id AND project_id=p_receipt.project_id
        FOR SHARE NOWAIT;
    SELECT * INTO destination FROM public.data_tables WHERE id=p_receipt.target_id AND project_id=p_receipt.project_id
        FOR SHARE NOWAIT;
    logical_id:=lodge_private.logical_access_target(p_receipt.project_id,'datatable',source.id);
    IF source.id IS NULL OR destination.id IS NULL OR NOT (%MAIN_OWNED_BRANCH_COPY_SOURCE%)
        OR source.tenant_id IS DISTINCT FROM destination.tenant_id
        OR source.live_transaction_id::text IS DISTINCT FROM p_receipt.expected->>'source_head'
        OR p_receipt.source_manifest IS DISTINCT FROM lodge_private.table_selection_snapshot(source.id)
        OR lodge_private.logical_access_target(p_receipt.project_id,'datatable',destination.id) IS DISTINCT FROM logical_id
        OR NOT EXISTS(SELECT 1 FROM public.project_branch_changes c JOIN public.project_branches b ON b.id=c.branch_id
            WHERE c.project_id=p_receipt.project_id AND c.resource_kind='datatable' AND c.resource_id=destination.id
                AND c.logical_resource_id=source.id AND c.branch_id=destination.project_branch_id
                AND c.change_type='updated' AND b.project_id=p_receipt.project_id AND b.status='active') THEN
        RETURN false;
    END IF;
    PERFORM lodge_private.assert_complete_access_operations(p_receipt.project_id,'datatable',source.id,NULL);
    IF p_receipt.principal_kind<>'' THEN
        PERFORM public.lodge_admitted_tuple_evidence(p_receipt.project_id,'datatable',source.id,'read',NULL);
    END IF;
    RETURN NOT EXISTS(SELECT 1 FROM public.access_rules r WHERE r.project_id=p_receipt.project_id AND r.enabled
        AND r.kind='classification' AND r.definition->>'target'='table_rows'
        AND r.definition->>'table_id'=logical_id::text AND NOT EXISTS(
            SELECT 1 FROM lodge_private.table_row_rule_targets applied WHERE applied.project_id=p_receipt.project_id
                AND applied.table_id=source.id AND applied.rule_id=r.id AND applied.applied_version=r.version
                AND applied.transaction_id=source.live_transaction_id));
END
$fn$;

CREATE FUNCTION lodge_private.require_complete_branch_publication() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt lodge_private.table_copy_publications%ROWTYPE;
BEGIN
    IF coalesce((NEW.expected->>'branch_publication')::boolean,false) THEN
        SELECT * INTO receipt FROM lodge_private.table_copy_publications
            WHERE transaction_id=NEW.transaction_id AND target_id=NEW.target_id;
        IF receipt.target_id IS NULL OR receipt.expected->>'complete' IS DISTINCT FROM 'true'
            OR NOT lodge_private.table_branch_publication_current(receipt) THEN
            RAISE EXCEPTION 'Complete current branch output proof required before commit' USING ERRCODE='42501';
        END IF;
    END IF;
    RETURN NULL;
END
$fn$;
CREATE CONSTRAINT TRIGGER table_branch_publication_complete
AFTER INSERT OR UPDATE ON lodge_private.table_copy_publications DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION lodge_private.require_complete_branch_publication();

REVOKE ALL ON FUNCTION lodge_attest_table_branch_copy(text,text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.table_branch_publication_current(lodge_private.table_copy_publications),
    lodge_private.require_complete_branch_publication() FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_attest_table_branch_copy(text,text,text) TO lodge_app;
END IF; END $grant$;
