CREATE OR REPLACE FUNCTION lodge_private.history_payload_sources(p_kind text DEFAULT NULL)
RETURNS TABLE(asset_kind text, table_name text, parent_column text)
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
    SELECT * FROM (VALUES
        ('entity', 'entity_restricted_properties', 'entity_id'),
        ('relationship', 'entity_restricted_properties', 'relationship_id'),
        ('entity', 'entity_identifier_claims', 'entity_id'),
        ('entity', 'ontology_property_values', 'entity_id'),
        ('entity', 'ontology_property_provenance', 'entity_id'),
        ('entity', 'entity_timeseries_observations', 'entity_id'),
        ('entity', 'entity_timeseries_cache', 'entity_id'),
        ('entity', 'entity_search_terms', 'entity_id'),
        ('entity', 'entity_profiles', 'entity_id'),
        ('entity', 'entity_geo_positions', 'entity_id'),
        ('entity', 'entity_brief_snapshots', 'entity_id'),
        ('entity', 'entity_embeddings', 'entity_id'),
        ('relationship', 'ontology_property_values', 'relationship_id'),
        ('relationship', 'ontology_property_provenance', 'relationship_id'),
        ('document', 'document_chunks', 'document_id'),
        ('document', 'document_elements', 'document_id'),
        ('network_workspace', 'network_workspace_entities', 'workspace_id'),
        ('network_graph_projection', 'network_graph_projection_nodes', 'projection_id'),
        ('network_graph_projection', 'network_graph_projection_edges', 'projection_id')
    ) sources(kind, name, parent)
    WHERE p_kind IS NULL OR kind = p_kind
$fn$;


-- The existing history collector treats protected values as content descendants.
-- Saved payloads retain their strongest requirements even after declassification.
CREATE TRIGGER lodge_history_payload_insert AFTER INSERT ON entity_restricted_properties REFERENCING NEW TABLE AS new_content
FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.propagate_history_payload_access();
CREATE TRIGGER lodge_history_payload_update AFTER UPDATE ON entity_restricted_properties REFERENCING OLD TABLE AS old_content NEW TABLE AS new_content
FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.propagate_history_payload_access();
CREATE TRIGGER lodge_history_payload_delete AFTER DELETE ON entity_restricted_properties REFERENCING OLD TABLE AS old_content
FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.propagate_history_payload_access();

CREATE FUNCTION lodge_private.on_protected_value_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text := CASE WHEN NEW.entity_id IS NOT NULL THEN 'entity' ELSE 'relationship' END;
    target uuid := coalesce(NEW.entity_id, NEW.relationship_id);
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.value IS NOT DISTINCT FROM OLD.value THEN RETURN NULL; END IF;
    PERFORM lodge_private.hold_access_record(NEW.project_id, kind, target);
    PERFORM lodge_private.enqueue_record(NEW.tenant_id, NEW.project_id, kind, target::text);
    PERFORM lodge_private.invalidate_rule_dependents(NEW.project_id, kind);
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_property_value_changed AFTER INSERT OR UPDATE ON entity_restricted_properties
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_protected_value_change();
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
