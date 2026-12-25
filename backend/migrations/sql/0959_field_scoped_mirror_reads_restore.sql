-- Restore the whole-record mirror checks of 0694.
DO $restore$
DECLARE target record;
BEGIN
    FOR target IN SELECT * FROM (VALUES
        ('ontology_property_values', 'entity_id', 'entities'),
        ('ontology_property_values', 'relationship_id', 'relationships'),
        ('ontology_property_provenance', 'entity_id', 'entities'),
        ('ontology_property_provenance', 'relationship_id', 'relationships'),
        ('entity_timeseries_property_refs', 'entity_id', 'entities'),
        ('entity_geo_positions', 'entity_id', 'entities'),
        ('geofence_occupancies', 'entity_id', 'entities'),
        ('network_graph_projection_nodes', 'entity_id', 'entities'),
        ('entity_search_terms', 'entity_id', 'entities'),
        ('network_workspace_entities', 'entity_id', 'entities'),
        ('geographic_workspace_entities', 'entity_id', 'entities'),
        ('network_graph_projection_edges', 'relationship_id', 'relationships'),
        ('access_principal_links', 'entity_id', 'entities')
    ) AS t(table_name, column_name, plural) LOOP
        EXECUTE format('DROP POLICY IF EXISTS lodge_property_mirror_%s_read ON public.%I',
            target.column_name, target.table_name);
        EXECUTE format(
            'CREATE POLICY lodge_property_mirror_%1$s_read ON public.%2$I AS RESTRICTIVE '
            'FOR SELECT USING (%1$I IS NULL OR %1$I <> ALL '
            '(ARRAY(SELECT public.lodge_property_hidden_%3$s())))',
            target.column_name, target.table_name, target.plural);
    END LOOP;
END
$restore$;
DROP FUNCTION public.lodge_clear_protected_values(text,uuid,text[]);
DROP FUNCTION public.lodge_property_hidden_locations();
DROP FUNCTION public.lodge_property_hidden_fields(text);
