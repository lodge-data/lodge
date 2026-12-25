-- A shared projection's freshness cannot depend on which source rows its viewer
-- can read. Return an opaque digest only, never counts, timestamps or source IDs.
--
-- Ontology projection runs count as in 0737 except the two kinds the graph
-- never reads and that are recorded without any graph input changing:
-- property writeback provenance runs and blocked contract runs. Every other
-- kind still counts, so a projector added later invalidates the graph until
-- it is shown not to matter.
CREATE OR REPLACE FUNCTION public.lodge_network_graph_source_digest(p_project uuid, p_branch uuid, p_mode text)
RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := nullif(current_setting('lodge.tenant_id',true),'')::uuid;
    project_tenant uuid;
    source_name text;
    sources text[];
    predicate text;
    branch_column text;
    part text;
    payload text := '';
    revision_id uuid;
BEGIN
    SELECT p.tenant_id, p.active_entity_graph_revision_id INTO project_tenant,revision_id
      FROM public.projects p WHERE p.id=p_project;
    IF NOT FOUND OR (tenant IS NOT NULL AND project_tenant IS NOT NULL
                     AND tenant IS DISTINCT FROM project_tenant) THEN
        RETURN NULL;
    END IF;
    IF p_branch IS NOT NULL THEN
        SELECT b.active_entity_graph_revision_id INTO revision_id
          FROM public.project_branches b WHERE b.id=p_branch AND b.project_id=p_project
            AND b.tenant_id IS NOT DISTINCT FROM project_tenant;
        IF NOT FOUND THEN RETURN NULL; END IF;
    END IF;
    IF p_mode='geo' THEN
        sources := ARRAY['entity_geo_positions','entity_type_definitions'];
    ELSIF p_mode='structural' THEN
        sources := ARRAY['ontology_schemas','entity_identifier_claims','entity_resolution_contracts',
                         'entity_resolution_decisions','entity_type_definitions'];
    ELSIF p_mode='graph' THEN
        sources := ARRAY['entities','entity_relationships','tabular_relationship_bundles',
            'entity_tabular_contributions','tabular_ontology_mappings','ontology_projection_runs',
            'project_branch_changes','ontology_entity_contributions','entity_document_contributions',
            'ontology_relationship_contributions','tabular_relationship_assertions','ontology_schemas',
            'entity_identifier_claims','entity_resolution_contracts','entity_resolution_decisions',
            'entity_type_definitions'];
    ELSE
        RAISE EXCEPTION 'Unknown network freshness mode' USING ERRCODE='22023';
    END IF;
    FOREACH source_name IN ARRAY sources LOOP
        IF source_name='tabular_relationship_assertions' THEN
            SELECT count(*)::text || ':' || coalesce(max(source_row.updated_at)::text,'') INTO part
              FROM public.tabular_relationship_assertions compact
              JOIN public.entity_tabular_contributions source_row
                ON source_row.id=compact.entity_tabular_contribution_id
               AND source_row.project_id=p_project
               AND source_row.tenant_id IS NOT DISTINCT FROM project_tenant
               AND __COMPACT_SAME_SCOPE__
             WHERE __COMPACT_MAIN__ OR source_row.project_branch_id=p_branch;
            payload := payload || '|' || source_name || ':' || part;
            CONTINUE;
        END IF;
        predicate := CASE source_name
            WHEN 'entities' THEN ' AND archived_at IS NULL'
            WHEN 'entity_identifier_claims' THEN ' AND revoked_at IS NULL'
            WHEN 'entity_resolution_contracts' THEN ' AND enabled IS TRUE'
            WHEN 'ontology_projection_runs' THEN
                ' AND coalesce(projector_id,'''') NOT LIKE ''property\_writeback:%'''
                || ' AND coalesce(projector_id,'''') <> ''ontology_contract'''
            ELSE '' END;
        SELECT a.attname INTO branch_column FROM pg_catalog.pg_attribute a
          WHERE a.attrelid=format('public.%I',source_name)::regclass
            AND a.attname=CASE WHEN source_name='project_branch_changes' THEN 'branch_id'
                              ELSE 'project_branch_id' END AND NOT a.attisdropped;
        IF branch_column IS NOT NULL AND source_name<>'tabular_ontology_mappings' THEN
            predicate := predicate || format(' AND (%s OR %I=$3)',
                __MAIN_PREDICATES__,branch_column);
        END IF;
        EXECUTE format(
            'SELECT count(*)::text || '':'' || coalesce(max(updated_at)::text,'''')'
            ' FROM public.%I WHERE project_id=$1 AND tenant_id IS NOT DISTINCT FROM $2%s',
            source_name,predicate)
            INTO part USING p_project,project_tenant,p_branch;
        payload := payload || '|' || source_name || ':' || part;
    END LOOP;
    IF p_mode<>'geo' THEN
        SELECT coalesce(id::text,'') || ':' || coalesce(updated_at::text,'') INTO part
          FROM public.entity_graph_revisions WHERE id=revision_id AND project_id=p_project
            AND tenant_id IS NOT DISTINCT FROM project_tenant;
        payload := payload || '|revision:' || coalesce(part,'');
    END IF;
    RETURN md5(p_project::text || ':' || coalesce(p_branch::text,'') || ':' || p_mode || payload);
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_network_graph_source_digest(uuid,uuid,text) FROM PUBLIC;
DO $grants$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION public.lodge_network_graph_source_digest(uuid,uuid,text) TO lodge_app;
END IF; END $grants$;
