CREATE TABLE lodge_private.table_row_signing_keys (
    project_id uuid PRIMARY KEY REFERENCES public.projects(id) ON DELETE CASCADE,
    secret bytea NOT NULL CHECK (octet_length(secret)=32)
);
CREATE TABLE lodge_private.table_row_rule_targets (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    table_id uuid NOT NULL REFERENCES public.data_tables(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL,
    applied_version integer NOT NULL CHECK (applied_version>0),
    transaction_id uuid NOT NULL REFERENCES public.data_table_transactions(id),
    PRIMARY KEY(project_id, table_id, rule_id)
);
REVOKE ALL ON lodge_private.table_row_signing_keys,
    lodge_private.table_row_rule_targets FROM PUBLIC;

-- Verify submitted evidence without giving a request role the signing key.
-- The caller must already be able to see this exact table under its live RLS.
CREATE FUNCTION lodge_table_row_provenance_valid(p_project uuid,p_table uuid,p_rows jsonb)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    secret bytea;
    evidence jsonb;
    payload jsonb;
BEGIN
    IF jsonb_typeof(p_rows)<>'array' OR jsonb_array_length(p_rows)>65536 THEN
        RETURN false;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.data_tables t WHERE t.id=p_table AND t.project_id=p_project
          AND lodge_private.history_caller_can_read(t.project_id,t.tenant_id,t.access_tuple_id)
          AND NOT EXISTS (SELECT 1 FROM lodge_private.access_record_holds h
              WHERE h.project_id=p_project AND h.target_kind='datatable' AND h.target_id=p_table)
    ) THEN
        RETURN false;
    END IF;
    SELECT k.secret INTO secret FROM lodge_private.table_row_signing_keys k
        WHERE k.project_id=p_project;
    IF secret IS NULL THEN RETURN false; END IF;
    FOR evidence IN SELECT value FROM jsonb_array_elements(p_rows) LOOP
        payload := (evidence->>'payload')::jsonb;
        IF payload->>'project' IS DISTINCT FROM p_project::text
            OR payload->>'table' IS DISTINCT FROM coalesce((
                SELECT logical_asset_id::text FROM lodge_private.asset_access_instances
                WHERE project_id=p_project AND asset_kind='datatable' AND asset_id=p_table
            ),p_table::text)
            OR payload->>'version' IS DISTINCT FROM '1'
            OR evidence->>'mac' !~ '^[0-9a-f]{64}$'
            OR public.digest(public.hmac(convert_to(evidence->>'payload','UTF8'),secret,'sha256'),'sha256')
                IS DISTINCT FROM public.digest(decode(evidence->>'mac','hex'),'sha256')
        THEN RETURN false; END IF;
    END LOOP;
    RETURN true;
EXCEPTION WHEN invalid_text_representation OR invalid_parameter_value THEN
    RETURN false;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_table_row_provenance_valid(uuid,uuid,jsonb) FROM PUBLIC;
