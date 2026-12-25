-- The raw spelling is private source evidence. NULL denotes an older unproven writer.
ALTER TABLE lodge_private.classification_instance_effects ADD COLUMN original_property_names text[];
ALTER TABLE lodge_private.property_rule_contributions ADD COLUMN original_property_names text[];
ALTER TABLE lodge_private.operation_rule_contributions ADD COLUMN original_property_names text[];

CREATE FUNCTION lodge_private.merge_column_originals(p_arrays jsonb)
RETURNS text[] LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE WHEN p_arrays IS NULL OR EXISTS(SELECT 1 FROM jsonb_array_elements(p_arrays) a
        WHERE a='null'::jsonb) THEN NULL ELSE ARRAY(
        SELECT DISTINCT name FROM jsonb_array_elements(p_arrays) a
        CROSS JOIN LATERAL jsonb_array_elements_text(a) name ORDER BY name) END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.merge_column_originals(jsonb) FROM PUBLIC;

-- Column-key repair is owner maintenance. No request can certify or remove a hold.
CREATE TABLE lodge_private.table_column_key_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    target_id uuid NOT NULL,
    status text NOT NULL CHECK(status IN ('verified','repaired','quarantined')),
    before_evidence jsonb NOT NULL,
    after_evidence jsonb NOT NULL,
    issues jsonb NOT NULL CHECK(jsonb_typeof(issues)='array'),
    after_digest text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_table_column_key_review_target ON lodge_private.table_column_key_reviews
    (project_id,target_id,created_at DESC,id);
ALTER TABLE lodge_private.table_column_key_reviews ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.table_column_key_reviews FROM PUBLIC;

CREATE FUNCTION lodge_private.table_column_key_evidence(p_project uuid,p_target uuid)
RETURNS jsonb LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
WITH family AS MATERIALIZED (
    SELECT d.id FROM public.data_tables d WHERE d.project_id=p_project AND (d.id=p_target OR EXISTS(
        SELECT 1 FROM lodge_private.asset_access_instances i WHERE i.project_id=p_project
          AND i.asset_kind='datatable' AND i.asset_id=d.id AND i.logical_asset_id=p_target))
), instances AS MATERIALIZED (
    SELECT e.* FROM lodge_private.classification_instance_effects e WHERE e.project_id=p_project
      AND e.target_kind='datatable' AND e.logical_asset_id=p_target
), properties AS MATERIALIZED (
    SELECT c.* FROM lodge_private.property_rule_contributions c WHERE c.project_id=p_project
      AND c.target_kind='datatable' AND c.target_id=p_target
), operations AS MATERIALIZED (
    SELECT c.* FROM lodge_private.operation_rule_contributions c WHERE c.project_id=p_project
      AND c.target_kind='datatable' AND c.target_id=p_target AND c.property_name<>''
), fields AS MATERIALIZED (
    SELECT c.* FROM public.access_requirement_contributions c WHERE c.project_id=p_project
      AND c.target_kind='datatable' AND c.target_id=p_target AND c.property_name IS NOT NULL
), rule_ids AS (
    SELECT rule_id AS id FROM instances UNION SELECT rule_id FROM properties
    UNION SELECT source_id FROM operations WHERE source_kind='rule'
), tuples AS (
    SELECT tuple_id AS id FROM instances UNION SELECT tuple_id FROM properties
    UNION SELECT tuple_id FROM operations UNION SELECT tuple_id FROM fields
)
SELECT jsonb_build_object(
    'project_id',p_project,'target_id',p_target,
    'tables',coalesce((SELECT jsonb_agg(to_jsonb(d) ORDER BY d.id) FROM public.data_tables d
        JOIN family f ON f.id=d.id),'[]'::jsonb),
    'schemas',coalesce((SELECT jsonb_agg(to_jsonb(s) ORDER BY s.id)
        FROM public.datatable_schema_snapshots s JOIN family f ON f.id=s.datatable_id),'[]'::jsonb),
    'versions',coalesce((SELECT jsonb_agg(to_jsonb(v) ORDER BY v.id) FROM public.asset_versions v
        WHERE v.project_id=p_project AND v.asset_kind='datatable'
          AND (v.asset_id=p_target OR v.asset_id IN(SELECT id FROM family))), '[]'::jsonb),
    'instances',coalesce((SELECT jsonb_agg(to_jsonb(e) ORDER BY e.rule_id,e.instance_id,e.operation,e.property_name)
        FROM instances e),'[]'::jsonb),
    'properties',coalesce((SELECT jsonb_agg(to_jsonb(c) ORDER BY c.rule_id,c.property_name) FROM properties c),'[]'::jsonb),
    'operations',coalesce((SELECT jsonb_agg(to_jsonb(c) ORDER BY c.source_kind,c.source_id,c.operation,c.property_name)
        FROM operations c),'[]'::jsonb),
    'fields',coalesce((SELECT jsonb_agg(to_jsonb(c) ORDER BY c.source_kind,c.source_id,c.property_name)
        FROM fields c),'[]'::jsonb),
    'rules',coalesce((SELECT jsonb_agg(to_jsonb(r) ORDER BY r.id) FROM public.access_rules r
        WHERE r.project_id=p_project AND r.id IN(SELECT id FROM rule_ids)),'[]'::jsonb),
    'tuples',coalesce((SELECT jsonb_agg(to_jsonb(t) ORDER BY t.id) FROM public.access_tuples t
        WHERE t.project_id=p_project AND t.id IN(SELECT id FROM tuples)),'[]'::jsonb),
    'projection',coalesce((SELECT jsonb_agg(to_jsonb(c) ORDER BY c.datatable_id,c.column_name)
        FROM public.access_column_requirements c WHERE c.project_id=p_project
            AND (c.datatable_id=p_target OR c.datatable_id IN(SELECT id FROM family))),'[]'::jsonb)
)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.table_column_key_evidence(uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.record_table_column_key_review(p_project uuid,p_target uuid,
    p_before jsonb,p_after jsonb,p_issues jsonb,p_status text)
RETURNS uuid LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE review_id uuid:=gen_random_uuid(); current_evidence jsonb;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    current_evidence:=lodge_private.table_column_key_evidence(p_project,p_target);
    IF p_status NOT IN ('verified','repaired','quarantined') OR p_issues IS NULL
       OR jsonb_typeof(p_issues)<>'array' OR p_before IS NULL OR p_after IS DISTINCT FROM current_evidence
       OR p_before->>'project_id' IS DISTINCT FROM p_project::text
       OR p_before->>'target_id' IS DISTINCT FROM p_target::text
       OR (p_status='quarantined') IS DISTINCT FROM (jsonb_array_length(p_issues)>0) THEN
        RAISE EXCEPTION 'Column key evidence is incomplete or changed' USING ERRCODE='23514';
    END IF;
    INSERT INTO lodge_private.table_column_key_reviews
        (id,project_id,target_id,status,before_evidence,after_evidence,issues,after_digest)
    VALUES(review_id,p_project,p_target,p_status,p_before,p_after,p_issues,
        encode(public.digest(convert_to(p_after::text,'UTF8'),'sha256'),'hex'));
    IF p_status='quarantined' THEN
        INSERT INTO lodge_private.access_record_holds
            (project_id,target_kind,target_id,source_kind,rule_id,instance_id,operations)
        VALUES(p_project,'datatable',p_target,'maintenance',review_id,'00000000-0000-0000-0000-000000000000',
            ARRAY['read','write','export','embed','agent','aggregate']);
    ELSE
        -- Only this maintenance source owns these holds. Ordinary rule holds survive.
        DELETE FROM lodge_private.access_record_holds h
        USING lodge_private.table_column_key_reviews r
        WHERE r.project_id=p_project AND r.target_id=p_target AND r.status='quarantined'
          AND h.project_id=p_project AND h.target_kind='datatable' AND h.target_id=p_target
          AND h.source_kind='maintenance' AND h.rule_id=r.id
          AND h.instance_id='00000000-0000-0000-0000-000000000000';
    END IF;
    RETURN review_id;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.record_table_column_key_review(uuid,uuid,jsonb,jsonb,jsonb,text) FROM PUBLIC;

CREATE FUNCTION lodge_private.assert_table_column_keys_ready()
RETURNS void LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE target record; evidence jsonb; digest text;
BEGIN
    FOR target IN
        SELECT project_id,logical_asset_id AS target_id FROM lodge_private.classification_instance_effects
          WHERE target_kind='datatable' AND property_name<>''
        UNION SELECT project_id,target_id FROM lodge_private.property_rule_contributions WHERE target_kind='datatable'
        UNION SELECT project_id,target_id FROM lodge_private.operation_rule_contributions
          WHERE target_kind='datatable' AND property_name<>''
        UNION SELECT project_id,target_id FROM public.access_requirement_contributions
          WHERE target_kind='datatable' AND property_name IS NOT NULL
        UNION SELECT project_id,target_id FROM lodge_private.table_column_key_reviews
    LOOP
        evidence:=lodge_private.table_column_key_evidence(target.project_id,target.target_id);
        digest:=encode(public.digest(convert_to(evidence::text,'UTF8'),'sha256'),'hex');
        IF NOT EXISTS(SELECT 1 FROM lodge_private.table_column_key_reviews r
            WHERE r.project_id=target.project_id AND r.target_id=target.target_id
              AND r.status IN ('verified','repaired') AND r.after_digest=digest)
          OR EXISTS(SELECT 1 FROM lodge_private.access_record_holds h
            JOIN lodge_private.table_column_key_reviews r ON r.id=h.rule_id AND r.project_id=h.project_id
            WHERE r.project_id=target.project_id AND r.target_id=target.target_id
              AND h.target_kind='datatable' AND h.target_id=target.target_id
              AND h.source_kind='maintenance') THEN
            RAISE EXCEPTION 'Column key repair is unresolved for project %, table %',target.project_id,target.target_id
                USING ERRCODE='23514';
        END IF;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.assert_table_column_keys_ready() FROM PUBLIC;

-- A quarantined table's retained payloads cannot bypass its current read hold.
CREATE POLICY lodge_table_column_key_review ON public.asset_versions AS RESTRICTIVE FOR SELECT
USING(asset_kind<>'datatable' OR NOT EXISTS(SELECT 1 FROM public.lodge_access_held_targets() h
    WHERE h.kind='datatable' AND h.id=asset_id));
CREATE POLICY lodge_table_column_key_review ON public.collab_documents AS RESTRICTIVE FOR SELECT
USING(asset_kind<>'datatable' OR NOT EXISTS(SELECT 1 FROM public.lodge_access_held_targets() h
    WHERE h.kind='datatable' AND h.id=asset_id));
CREATE POLICY lodge_table_column_key_review ON public.datatable_schema_snapshots AS RESTRICTIVE FOR SELECT
USING(NOT EXISTS(SELECT 1 FROM public.lodge_access_held_targets() h
    WHERE h.kind='datatable' AND h.id=datatable_id));
