-- A project can contain private documents without its ontology inputs being
-- private. This predicate is deliberately independent of the caller: it is
-- true only while every input of a shared cohort summary is unclassified.
-- Any unknown or pending access state keeps the existing restricted path.
CREATE OR REPLACE FUNCTION lodge_summary_inputs_open(p_project uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    caller_role text := CASE current_setting('role')
        WHEN 'none' THEN session_user ELSE current_setting('role') END;
    privileged boolean;
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE')
      INTO privileged
      FROM pg_roles r JOIN pg_class c ON c.oid = 'public.access_tuples'::regclass
     WHERE r.rolname = caller_role;
    IF NOT coalesce(privileged, false) AND NOT public.lodge_has_access_principal() THEN
        RETURN false;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.projects p WHERE p.id = p_project
          AND (coalesce(privileged, false) OR p.tenant_id IS NULL OR p.tenant_id = tenant)
    ) THEN
        RETURN false;
    END IF;

    RETURN NOT EXISTS (
        SELECT 1 FROM public.access_rules r
         WHERE r.project_id = p_project AND r.enabled AND r.kind = 'classification'
    ) AND NOT EXISTS (
        SELECT 1 FROM lodge_private.access_record_holds h WHERE h.project_id = p_project
    ) AND NOT EXISTS (
        SELECT 1 FROM lodge_private.access_field_sources f WHERE f.project_id = p_project
    ) AND NOT EXISTS (
        SELECT 1 FROM lodge_private.operation_rule_contributions o WHERE o.project_id = p_project
    ) AND NOT EXISTS (
        SELECT 1 FROM public.access_column_requirements c WHERE c.project_id = p_project
    ) AND NOT EXISTS (
        SELECT 1 FROM lodge_private.table_row_rule_targets t WHERE t.project_id = p_project
    ) AND NOT EXISTS (
        SELECT 1 FROM lodge_private.bundled_relationship_access b WHERE b.project_id = p_project
    ) AND NOT EXISTS (
        SELECT 1 FROM public.access_requirement_contributions a
         WHERE a.project_id = p_project
           AND a.target_kind IN ('entity', 'relationship', 'datatable', 'tabular_ontology_mapping')
    ) AND NOT EXISTS (
        SELECT 1 FROM public.tabular_ontology_mappings m
        JOIN public.data_tables d ON d.id = m.datatable_id
         WHERE m.project_id = p_project AND m.status = 'active'
           AND (d.row_authentication_required OR jsonb_typeof(d.columns::jsonb) IS DISTINCT FROM 'array'
             OR EXISTS (SELECT 1 FROM jsonb_array_elements(
                 CASE WHEN jsonb_typeof(d.columns::jsonb) = 'array' THEN d.columns::jsonb
                      ELSE '[]'::jsonb END
             ) column_definition WHERE jsonb_typeof(column_definition) IS DISTINCT FROM 'object'
                 OR nullif(column_definition->>'name', '') IS NULL
                 OR column_definition->>'name'
                 IN ('__lodge_access_sources', '__lodge_access_tuple')
                 OR (column_definition ? 'access_markings'
                     AND column_definition->'access_markings' IS DISTINCT FROM '[]'::jsonb)))
    ) AND NOT EXISTS (
        WITH tuples AS MATERIALIZED (SELECT id FROM public.access_tuples WHERE project_id = p_project)
        SELECT 1 FROM public.entities WHERE access_tuple_id IN (SELECT id FROM tuples)
        UNION ALL SELECT 1 FROM public.entity_relationships WHERE access_tuple_id IN (SELECT id FROM tuples)
        UNION ALL SELECT 1 FROM public.entity_restricted_properties WHERE access_tuple_id IN (SELECT id FROM tuples)
        UNION ALL SELECT 1 FROM public.ontology_property_values WHERE access_tuple_id IN (SELECT id FROM tuples)
        UNION ALL SELECT 1 FROM public.entity_timeseries_cache WHERE access_tuple_id IN (SELECT id FROM tuples)
        UNION ALL SELECT 1 FROM public.entity_timeseries_observations WHERE access_tuple_id IN (SELECT id FROM tuples)
        UNION ALL SELECT 1 FROM public.data_tables WHERE access_tuple_id IN (SELECT id FROM tuples)
        UNION ALL SELECT 1 FROM public.tabular_ontology_mappings WHERE access_tuple_id IN (SELECT id FROM tuples)
    );
END
$fn$;
REVOKE ALL ON FUNCTION lodge_summary_inputs_open(uuid) FROM PUBLIC;
DO $grant$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_summary_inputs_open(uuid) TO lodge_app;
    END IF;
END $grant$;
