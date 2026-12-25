-- Whether reads of p_project's graph can differ between callers right now: an
-- entity, relationship or graph projection of it carries an effective requirement,
-- a property of one is protected, an operation is restricted on one, a record is
-- held, or a classification rule is enabled.
--
-- lodge_project_has_access_tuples answers whether the project ever interned a tuple.
-- Tuples are never removed, so it stays true after every record has been opened and
-- for tuples that only ever governed files, documents, tables or pipelines. Readers
-- of the graph ask this instead; caches whose reads span other assets keep asking
-- that one.
--
-- Every requirement a graph read applies lives in one of the rows probed here:
--   * entities.access_tuple_id and entity_relationships.access_tuple_id are the
--     effective read requirements (lodge_record_access combines a relationship's own
--     requirement with both endpoints'). Contributions write them through
--     lodge_recompute_access_requirement; history restores write the own column
--     directly (0689). Either way the effective column probed here carries it.
--   * Profiles, property values, coordinates, search terms, embeddings, claims,
--     time series, briefs, provenance and projection rows hold no requirement of
--     their own: lodge_record_access derives theirs from the entity, relationship
--     or projection row they belong to.
--   * Bundled relationships keep their own requirement in bundled_relationship_access;
--     an unresolved bundle is hidden until its requirement is known.
--   * Protected properties are entity_restricted_properties rows, field contributions
--     and property rule contributions; merged protected values are
--     merged_property_values rows.
--   * Operation-only requirements (embed, aggregate, export, agent, write) are
--     operation_rule_contributions rows, absent from access_tuple_id.
--   * Holds hide records before their requirement exists; an enabled classification
--     rule may hold or classify at any moment.
-- Each probe is a single index range scan bounded by the project. The SELECT
-- policies on the tables a packed graph reads are pinned by
-- test_graph_read_policy_pin_contract.py: a new policy must be checked against
-- this list before it is re-pinned.
CREATE OR REPLACE FUNCTION public.lodge_project_has_graph_restrictions(p_project uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    project_tenant uuid;
BEGIN
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    -- False would release the shared graph, so a project this caller cannot place
    -- answers restricted.
    IF NOT FOUND OR (tenant IS NOT NULL AND project_tenant IS NOT NULL
                     AND project_tenant IS DISTINCT FROM tenant) THEN
        RETURN true;
    END IF;
    RETURN EXISTS (SELECT 1 FROM public.access_rules r WHERE r.project_id = p_project
                   AND r.enabled AND r.kind = 'classification')
        OR EXISTS (SELECT 1 FROM lodge_private.access_record_holds h
                   WHERE h.project_id = p_project)
        OR EXISTS (SELECT 1 FROM public.entities e
                   WHERE e.project_id = p_project AND e.access_tuple_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM public.entity_relationships r
                   WHERE r.project_id = p_project AND r.access_tuple_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM public.network_graph_projections g
                   WHERE g.project_id = p_project AND g.access_tuple_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM lodge_private.bundled_relationship_access b
                   WHERE b.project_id = p_project)
        OR EXISTS (SELECT 1 FROM public.tabular_relationship_bundles b
                   WHERE b.project_id = p_project AND NOT b.access_resolved)
        OR EXISTS (SELECT 1 FROM public.access_requirement_contributions c
                   WHERE c.project_id = p_project
                     AND c.target_kind IN ('entity', 'relationship', 'network_graph_projection'))
        OR EXISTS (SELECT 1 FROM lodge_private.operation_rule_contributions o
                   WHERE o.project_id = p_project
                     AND o.target_kind IN ('entity', 'relationship', 'network_graph_projection'))
        OR EXISTS (SELECT 1 FROM lodge_private.property_rule_contributions c
                   WHERE c.project_id = p_project AND c.target_kind IN ('entity', 'relationship'))
        OR EXISTS (SELECT 1 FROM public.entity_restricted_properties x
                   WHERE x.project_id = p_project)
        OR EXISTS (SELECT 1 FROM lodge_private.merged_property_values m
                   WHERE m.project_id = p_project);
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_project_has_graph_restrictions(uuid) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_project_has_graph_restrictions(uuid) TO lodge_app;
    END IF;
END
$grants$;
