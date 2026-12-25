CREATE TABLE lodge_private.table_row_reviews (
    id uuid PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    table_id uuid NOT NULL REFERENCES public.data_tables(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL,
    rule_version integer NOT NULL CHECK(rule_version>0),
    rule_definition jsonb NOT NULL,
    expected_transaction_id uuid,
    source_snapshot jsonb NOT NULL,
    actor_id uuid NOT NULL,
    job_id uuid NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    completed_transaction_id uuid,
    CHECK((completed_at IS NULL)=(completed_transaction_id IS NULL))
);
REVOKE ALL ON lodge_private.table_row_reviews FROM PUBLIC;

CREATE FUNCTION lodge_private.table_row_source_snapshot(p_table uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('transaction',t.live_transaction_id,'columns',t.columns,
        'storage_format',t.storage_format,'archive',t.archived_parquet_key,
        'branch',t.project_branch_id,'tenant',t.tenant_id,'archived_at',t.archived_at,
        'files',coalesce((SELECT jsonb_agg(jsonb_build_array(f.id,f.parquet_object_key,
            f.content,f.row_count) ORDER BY f.id) FROM public.data_table_files f
            WHERE f.datatable_id=t.id AND f.end_transaction_id IS NULL),'[]'::jsonb))
    FROM public.data_tables t WHERE t.id=p_table
$fn$;
REVOKE ALL ON FUNCTION lodge_private.table_row_source_snapshot(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_request_table_row_review(p_project uuid,p_table uuid,p_transaction uuid,
    p_rule uuid,p_version integer) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source public.data_tables%ROWTYPE; rule public.access_rules%ROWTYPE;
    actor uuid; review uuid:=gen_random_uuid(); job uuid:=gen_random_uuid(); logical_id uuid;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact row-rule administration receipt required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    SELECT * INTO source FROM public.data_tables WHERE id=p_table AND project_id=p_project FOR SHARE;
    SELECT * INTO rule FROM public.access_rules WHERE id=p_rule AND project_id=p_project
        AND version=p_version AND enabled FOR SHARE;
    SELECT coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id=p_project AND asset_kind='datatable' AND asset_id=p_table),p_table)
        INTO logical_id;
    IF source.id IS NULL OR rule.id IS NULL
        OR source.live_transaction_id IS DISTINCT FROM p_transaction
        OR rule.kind<>'classification' OR rule.definition->>'target'<>'table_rows'
        OR (rule.definition->>'table_id')::uuid IS DISTINCT FROM logical_id
        OR (p_transaction IS NULL AND source.archived_parquet_key IS NULL) THEN
        RAISE EXCEPTION 'The table or row rule changed; reload before review' USING ERRCODE='23514';
    END IF;
    INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
        VALUES(job,source.tenant_id,p_project,'input_approve',
            jsonb_build_object('table_row_review_id',review),actor);
    INSERT INTO lodge_private.table_row_reviews(id,project_id,table_id,rule_id,rule_version,
        rule_definition,expected_transaction_id,source_snapshot,actor_id,job_id)
        VALUES(review,p_project,p_table,p_rule,p_version,rule.definition,p_transaction,
            lodge_private.table_row_source_snapshot(p_table),actor,job);
    RETURN job;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_request_table_row_review(uuid,uuid,uuid,uuid,integer) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_request_table_row_review(uuid,uuid,uuid,uuid,integer),
        lodge_table_row_provenance_valid(uuid,uuid,jsonb) TO lodge_app;
END IF; END $grant$;

-- Administrators must be able to select the held input they are reviewing.
-- This receiver reveals only the exact rule's source metadata, never bytes,
-- schema, storage keys, population counts or another rule's held source.
CREATE FUNCTION lodge_table_row_review_sources(p_project uuid,p_rule uuid)
RETURNS TABLE(id uuid,name text,live_transaction_id uuid,branch_id uuid,branch_name text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE; logical_id uuid; receipt_target text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    SELECT * INTO rule FROM public.access_rules WHERE access_rules.id=p_rule
        AND project_id=p_project AND enabled AND kind='classification' FOR SHARE;
    receipt_target:='row-review:'||p_rule::text||':'||rule.version::text||':'||
        encode(public.digest(rule.definition::text,'sha256'),'hex');
    IF rule.id IS NULL OR coalesce(rule.definition->>'target','record')<>'table_rows'
        OR NOT lodge_private.transfer_principal_current(p_project)
        OR NOT public.lodge_access_admin_write_allowed(p_project,'read',p_project::text)
        OR NOT public.lodge_access_admin_write_allowed(p_project,'rules',receipt_target) THEN
        RAISE EXCEPTION 'Current exact table row review admission required' USING ERRCODE='42501';
    END IF;
    logical_id:=(rule.definition->>'table_id')::uuid;
    RETURN QUERY SELECT t.id,t.display_name::text,t.live_transaction_id,t.project_branch_id,b.name::text
        FROM public.data_tables t JOIN public.projects p ON p.id=t.project_id
        LEFT JOIN public.project_branches b ON b.id=t.project_branch_id AND b.project_id=p_project
        LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=t.project_id
            AND i.asset_kind='datatable' AND i.asset_id=t.id
        WHERE t.project_id=p_project AND coalesce(i.logical_asset_id,t.id)=logical_id
            AND coalesce(t.tenant_id,p.tenant_id) IS NOT DISTINCT FROM
                nullif(current_setting('lodge.tenant_id',true),'')::uuid
            AND lodge_private.history_caller_can_read(t.project_id,coalesce(t.tenant_id,p.tenant_id),t.access_tuple_id)
            AND NOT EXISTS(SELECT 1 FROM lodge_private.access_record_holds h
                WHERE h.project_id=p_project AND h.target_kind='datatable' AND h.target_id=logical_id
                    AND 'read'=ANY(h.operations) AND h.rule_id<>p_rule)
            AND NOT EXISTS(SELECT 1 FROM public.access_rules other WHERE other.project_id=p_project
                AND other.id<>p_rule AND other.enabled AND other.kind='classification'
                AND other.applied_version<>other.version
                AND (NOT other.definition ? 'operations' OR (other.definition->'operations') ? 'read')
                AND ((coalesce(other.definition->>'target','record')='record'
                    AND (other.definition #> '{selector,asset_kinds}') ? 'datatable')
                    OR (other.definition->>'target'='table_rows'
                        AND other.definition->>'table_id'=logical_id::text)))
        ORDER BY t.project_branch_id NULLS FIRST,t.id;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_table_row_review_sources(uuid,uuid) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_table_row_review_sources(uuid,uuid) TO lodge_app;
END IF; END $grant$;
