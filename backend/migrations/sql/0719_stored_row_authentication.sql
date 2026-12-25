-- Once physical rows are authenticated, omitting their schema marker cannot
-- turn the same table back into an unsigned legacy source.
ALTER TABLE public.data_tables ADD COLUMN row_authentication_required boolean NOT NULL DEFAULT false;
UPDATE public.data_tables t SET row_authentication_required=true WHERE
    EXISTS(SELECT 1 FROM jsonb_array_elements(t.columns::jsonb) c WHERE c->>'name'='__lodge_access_sources')
    OR EXISTS(SELECT 1 FROM public.asset_versions v WHERE v.project_id=t.project_id
        AND v.asset_kind='datatable' AND v.asset_id=lodge_private.logical_access_target(t.project_id,'datatable',t.id)
        AND EXISTS(SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(v.snapshot->'columns')='array'
            THEN v.snapshot->'columns' ELSE '[]'::jsonb END) c WHERE c->>'name'='__lodge_access_sources'));
CREATE FUNCTION lodge_private.retain_table_row_authentication() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE authenticated boolean;
BEGIN
    authenticated:=EXISTS(SELECT 1 FROM jsonb_array_elements(NEW.columns::jsonb) c
        WHERE c->>'name'='__lodge_access_sources');
    IF TG_OP='UPDATE' THEN
        NEW.row_authentication_required:=NEW.row_authentication_required OR OLD.row_authentication_required;
    END IF;
    NEW.row_authentication_required:=NEW.row_authentication_required OR authenticated;
    IF NEW.row_authentication_required AND NOT authenticated THEN
        RAISE EXCEPTION 'Persisted row authentication cannot be removed' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER zz_lodge_retain_row_authentication BEFORE INSERT OR UPDATE ON public.data_tables
    FOR EACH ROW EXECUTE FUNCTION lodge_private.retain_table_row_authentication();

DO $admission$ DECLARE definition text; validation text; anchor text; guard text; BEGIN
    definition:=pg_get_functiondef('lodge_private.table_selection_admit(uuid,uuid,text,text[])'::regprocedure);
    validation:='OR cardinality(p_columns)=0 OR cardinality(p_columns)>4096';
    anchor:='logical_id:=lodge_private.logical_access_target(p_project,''datatable'',p_table);';
    IF position(validation IN definition)=0 OR position(anchor IN definition)=0 THEN
        RAISE EXCEPTION 'Exact table selection admission template changed'; END IF;
    guard:=$guard$
    IF (cardinality(p_columns)=0 AND (source.row_count<>0 OR EXISTS(
        SELECT 1 FROM jsonb_array_elements(source.columns::jsonb) c
        WHERE c->>'name' NOT IN ('__row_id','__lodge_access_tuple','__lodge_access_sources',
            '__lodge_managed_cell_fingerprints','__lodge_provider_evidence_refs'))))
        OR (source.row_authentication_required AND NOT EXISTS(
            SELECT 1 FROM jsonb_array_elements(source.columns::jsonb) c WHERE c->>'name'='__lodge_access_sources')) THEN
        RAISE EXCEPTION 'Complete persisted table schema required' USING ERRCODE='42501';
    END IF;
    $guard$;
    definition:=replace(definition,validation,'OR cardinality(p_columns)>4096');
    EXECUTE replace(definition,anchor,guard||anchor);
END $admission$;
REVOKE ALL ON FUNCTION lodge_private.retain_table_row_authentication() FROM PUBLIC;

-- Batch sizes are reader bounded. A single valid cell remains complete even
-- when its lossless representation exceeds the normal batch byte target.
DO $large_cells$ DECLARE definition text; fragment text:='OR octet_length(p_rows)>8388608 '; BEGIN
    definition:=pg_get_functiondef('public.lodge_sign_table_destination_rows(text,text,text)'::regprocedure);
    IF position(fragment IN definition)=0 THEN RAISE EXCEPTION 'Destination row template changed'; END IF;
    EXECUTE replace(definition,fragment,'');
END $large_cells$;
