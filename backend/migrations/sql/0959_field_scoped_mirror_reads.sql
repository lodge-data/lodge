-- A protected field hides only what can carry its value.
--
-- 0694 hid every row of every table keyed by an entity or relationship once
-- the reader lacked any one protected field of that record. That kept values
-- safe, but a person who may open a record and not one of its fields lost the
-- record from search, graphs, maps, workspaces, filters and value menus.
--
-- Tables now fall in three groups:
-- * one row per property: hide the rows of the fields the reader lacks;
-- * no property values (names, aliases, membership, graph structure): follow
--   the record's own access only, like every unrestricted record;
-- * placements: hide them only when a field they were placed from is hidden.
-- Tables that mix several properties' values in one row keep the whole-record
-- check (profiles, embeddings, briefs, identifier claims, contributions, state
-- context, rule firings, fact proposals, run snapshots, source caches).

-- Each hidden field as a (target id, property name) pair. The policies read it
-- through an uncorrelated NOT IN, which Postgres runs once per statement as a
-- hashed subplan, so each row costs one hash probe however many fields hide.
CREATE FUNCTION public.lodge_property_hidden_fields(p_kind text)
RETURNS TABLE(target_id uuid, property_name text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT coalesce(i.asset_id, r.target_id), r.property_name
    FROM lodge_private.access_field_sources r
    LEFT JOIN lodge_private.asset_access_instances i ON i.project_id = r.project_id
        AND i.asset_kind = r.target_kind AND i.logical_asset_id = r.target_id
    JOIN public.projects p ON p.id = r.project_id
    WHERE r.target_kind = p_kind
      AND (NULLIF(current_setting('lodge.tenant_id', true), '') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
      AND NOT EXISTS (SELECT 1 FROM public.principal_visible_tuples v WHERE v.tuple_id = r.tuple_id
        AND v.principal_kind = current_setting('lodge.principal_kind', true)
        AND v.principal_id = current_setting('lodge.principal_id', true))
$fn$;
REVOKE ALL ON FUNCTION public.lodge_property_hidden_fields(text) FROM PUBLIC;

-- Entities whose placement reads a field the reader lacks. A placement with no
-- recorded source is treated as reading every field of its record.
CREATE FUNCTION public.lodge_property_hidden_locations() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH hidden AS MATERIALIZED (
        SELECT target_id, property_name FROM public.lodge_property_hidden_fields('entity'))
    SELECT DISTINCT g.entity_id FROM public.entity_geo_positions g
    WHERE g.entity_id IN (SELECT target_id FROM hidden)
      AND (g.source_property_names IS NULL
       OR jsonb_typeof(g.source_property_names) <> 'object'
       OR g.source_property_names = '{}'::jsonb
       OR EXISTS (SELECT 1 FROM jsonb_each_text(g.source_property_names) source(axis, name)
           JOIN hidden h ON h.target_id = g.entity_id AND h.property_name = source.name))
$fn$;
REVOKE ALL ON FUNCTION public.lodge_property_hidden_locations() FROM PUBLIC;

DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_property_hidden_fields(text) TO lodge_app;
        GRANT EXECUTE ON FUNCTION public.lodge_property_hidden_locations() TO lodge_app;
    END IF;
END
$grants$;

-- One row per property. A row that names no property can hold any field.
DO $per_property$
DECLARE target record;
BEGIN
    FOR target IN SELECT * FROM (VALUES
        ('ontology_property_values', 'entity_id', 'entity', 'entities'),
        ('ontology_property_values', 'relationship_id', 'relationship', 'relationships'),
        ('ontology_property_provenance', 'entity_id', 'entity', 'entities'),
        ('ontology_property_provenance', 'relationship_id', 'relationship', 'relationships'),
        ('entity_timeseries_property_refs', 'entity_id', 'entity', 'entities')
    ) AS t(table_name, column_name, kind, plural) LOOP
        EXECUTE format('DROP POLICY lodge_property_mirror_%s_read ON public.%I',
            target.column_name, target.table_name);
        EXECUTE format(
            'CREATE POLICY lodge_property_mirror_%1$s_read ON public.%2$I AS RESTRICTIVE '
            'FOR SELECT USING (%1$I IS NULL OR CASE WHEN property_name IS NULL '
            'THEN %1$I <> ALL (ARRAY(SELECT public.lodge_property_hidden_%3$s())) '
            'ELSE (%1$I, property_name) NOT IN (SELECT h.target_id, h.property_name '
            'FROM public.lodge_property_hidden_fields(%4$L) h) END)',
            target.column_name, target.table_name, target.plural, target.kind);
    END LOOP;
END
$per_property$;

-- Placements and what is derived from them.
DROP POLICY lodge_property_mirror_entity_id_read ON public.entity_geo_positions;
CREATE POLICY lodge_property_mirror_entity_id_read ON public.entity_geo_positions AS RESTRICTIVE
FOR SELECT USING (entity_id IS NULL
    OR entity_id <> ALL (ARRAY(SELECT public.lodge_property_hidden_locations())));
DROP POLICY lodge_property_mirror_entity_id_read ON public.geofence_occupancies;
CREATE POLICY lodge_property_mirror_entity_id_read ON public.geofence_occupancies AS RESTRICTIVE
FOR SELECT USING (entity_id IS NULL
    OR entity_id <> ALL (ARRAY(SELECT public.lodge_property_hidden_locations())));
-- Layout and centrality come from relationships; only the map coordinates
-- come from a placement.
DROP POLICY lodge_property_mirror_entity_id_read ON public.network_graph_projection_nodes;
CREATE POLICY lodge_property_mirror_entity_id_read ON public.network_graph_projection_nodes
AS RESTRICTIVE FOR SELECT USING (entity_id IS NULL
    OR (geo_x IS NULL AND geo_y IS NULL AND geo_z IS NULL)
    OR entity_id <> ALL (ARRAY(SELECT public.lodge_property_hidden_locations())));

-- No property values: names and aliases, membership, structure and links.
DROP POLICY lodge_property_mirror_entity_id_read ON public.entity_search_terms;
DROP POLICY lodge_property_mirror_entity_id_read ON public.network_workspace_entities;
DROP POLICY lodge_property_mirror_entity_id_read ON public.geographic_workspace_entities;
DROP POLICY lodge_property_mirror_relationship_id_read ON public.network_graph_projection_edges;
DROP POLICY lodge_property_mirror_entity_id_read ON public.access_principal_links;

-- Remove protected values. The record's public JSON never holds them, so a
-- writer that drops a key from it cannot express the removal; it names the
-- fields instead. The caller must be able to read each value it removes,
-- exactly as writing one requires.
CREATE FUNCTION public.lodge_clear_protected_values(p_kind text, p_id uuid, p_names text[])
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE protected record; removed integer:=0;
BEGIN
    IF p_kind NOT IN ('entity','relationship') THEN
        RAISE EXCEPTION 'unsupported protected value target %', p_kind USING ERRCODE='22023';
    END IF;
    FOR protected IN SELECT v.id,v.project_id,v.tenant_id,v.access_tuple_id
        FROM public.entity_restricted_properties v
        WHERE (CASE WHEN p_kind='entity' THEN v.entity_id ELSE v.relationship_id END)=p_id
          AND v.property_name=ANY(p_names) AND v.property_name<>'__lodge_context_summary__'
          AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
               OR v.tenant_id IS NOT DISTINCT FROM NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
        FOR UPDATE
    LOOP
        IF NOT lodge_private.history_caller_can_read(protected.project_id,protected.tenant_id,
            protected.access_tuple_id) THEN
            RAISE EXCEPTION 'not permitted to change this property' USING ERRCODE='42501';
        END IF;
        DELETE FROM public.entity_restricted_properties WHERE id=protected.id;
        removed:=removed+1;
    END LOOP;
    RETURN removed;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_clear_protected_values(text,uuid,text[]) FROM PUBLIC;
DO $clear_grant$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_clear_protected_values(text,uuid,text[]) TO lodge_app;
    END IF;
END
$clear_grant$;
