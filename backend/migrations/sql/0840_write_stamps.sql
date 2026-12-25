-- Write-time stamps that the cross-project read policies rely on (revision 0840).
--
-- The policies decide a same-project row from columns alone, so the columns must not
-- depend on the writer. Each function is a definer: a writer that cannot see an entity
-- of another project must not be able to leave its project out. Every lookup is by
-- primary key.

-- A projection node names the owning project of an entity of another project. The
-- node policy reads NULL as the projection's own project, so the stamp is forced on
-- every write that could change it.
CREATE OR REPLACE FUNCTION lodge_private.stamp_projection_node_project()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    entity_project uuid;
    projection_project uuid;
BEGIN
    SELECT e.project_id, g.project_id INTO entity_project, projection_project
      FROM public.entities e, public.network_graph_projections g
     WHERE e.id = NEW.entity_id AND g.id = NEW.projection_id;
    NEW.entity_project_id :=
        CASE WHEN entity_project IS DISTINCT FROM projection_project THEN entity_project END;
    RETURN NEW;
END
$fn$;

-- A child record of a relationship that names an entity of another project lists its
-- project in lodge_private.cross_project_link_projects, the list the edge stamp trigger
-- fills. The child-record policies pass a row of an unlisted project by one comparison,
-- so such a row must list its project before anyone reads it. A row whose endpoints all
-- belong to its own project, the overwhelming majority, costs one index probe.
CREATE OR REPLACE FUNCTION lodge_private.register_child_cross_project_endpoints()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    endpoints uuid[];
BEGIN
    IF TG_TABLE_NAME = 'ontology_relationship_contributions' THEN
        endpoints := ARRAY[NEW.from_entity_id, NEW.to_entity_id];
    ELSIF TG_TABLE_NAME = 'ontology_graph_fact_proposals' THEN
        endpoints := ARRAY[NEW.from_entity_id, NEW.to_entity_id, NEW.target_entity_id];
    ELSIF TG_TABLE_NAME = 'tabular_materialization_run_relationship_observations' THEN
        endpoints := ARRAY[NEW.source_entity_id, NEW.target_entity_id];
    ELSE
        RAISE EXCEPTION 'no endpoint columns are declared for %', TG_TABLE_NAME;
    END IF;
    endpoints := array_remove(endpoints, NULL);
    IF cardinality(endpoints) = 0 THEN
        RETURN NEW;
    END IF;
    IF EXISTS (SELECT 1 FROM public.entities e
                WHERE e.id = ANY (endpoints) AND e.project_id IS DISTINCT FROM NEW.project_id)
       AND NOT EXISTS (SELECT 1 FROM lodge_private.cross_project_link_projects linking
                        WHERE linking.project_id = NEW.project_id) THEN
        INSERT INTO lodge_private.cross_project_link_projects (project_id)
        VALUES (NEW.project_id) ON CONFLICT (project_id) DO NOTHING;
    END IF;
    RETURN NEW;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.stamp_projection_node_project() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.register_child_cross_project_endpoints() FROM PUBLIC;
