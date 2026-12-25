-- Scope requirements follow persisted entity lineage independently of steward
-- markings. Rebuild from non-lineage sources so deleting an edge or the last
-- independent source also releases cycles instead of preserving a stale floor.
CREATE OR REPLACE FUNCTION lodge_private.refresh_entity_lineage_scope(p_project uuid, p_roots uuid[])
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE edge record;
BEGIN
    IF cardinality(p_roots) IS NULL OR cardinality(p_roots)=0 THEN RETURN; END IF;
    PERFORM lodge_private.marking_project_fence(p_project);
    IF NOT EXISTS(SELECT 1 FROM public.access_requirement_contributions c
        JOIN public.access_tuples t ON t.id=c.tuple_id AND t.project_id=c.project_id
        WHERE c.project_id=p_project AND c.target_kind='entity' AND c.property_name IS NULL
          AND t.scope_requirements<>'[]'::jsonb) THEN RETURN; END IF;
    -- The source trigger excludes lineage writes, so this never walks again
    -- while publishing the edge-owned contributions below.
    -- Logical ids give branch copies the same source-owned requirement.
    FOR edge IN
        WITH RECURSIVE graph AS MATERIALIZED (
            SELECT e.id,
                coalesce(ui.logical_asset_id,u.id) AS upstream,
                coalesce(di.logical_asset_id,d.id) AS downstream
            FROM public.asset_edges e
            JOIN public.entities u ON u.id=e.upstream_id AND u.project_id=p_project
            JOIN public.entities d ON d.id=e.downstream_id AND d.project_id=p_project
            LEFT JOIN lodge_private.asset_access_instances ui ON ui.project_id=p_project
                AND ui.asset_kind='entity' AND ui.asset_id=u.id
            LEFT JOIN lodge_private.asset_access_instances di ON di.project_id=p_project
                AND di.asset_kind='entity' AND di.asset_id=d.id
            WHERE e.upstream_kind='entity' AND e.downstream_kind='entity'
              AND e.tenant_id IS NOT DISTINCT FROM u.tenant_id
              AND e.tenant_id IS NOT DISTINCT FROM d.tenant_id
        ), descendants(id) AS (
            SELECT unnest(p_roots)
            UNION SELECT g.downstream FROM descendants a JOIN graph g ON g.upstream=a.id
        ), ancestors(target,id) AS (
            SELECT DISTINCT upstream,upstream FROM graph WHERE downstream IN (SELECT id FROM descendants)
            UNION SELECT a.target,g.upstream FROM ancestors a JOIN graph g ON g.downstream=a.id
        ), scopes AS (
            SELECT a.target,jsonb_agg(DISTINCT r.value) AS requirements
            FROM ancestors a JOIN public.access_requirement_contributions c
                ON c.project_id=p_project AND c.target_kind='entity' AND c.target_id=a.id
                  AND c.property_name IS NULL AND c.source_kind<>'lineage'
            JOIN public.access_tuples t ON t.id=c.tuple_id AND t.project_id=p_project
            CROSS JOIN LATERAL jsonb_array_elements(t.scope_requirements) r(value)
            GROUP BY a.target
        ), desired AS (
            SELECT g.id AS source_id,g.downstream AS target_id,
                public.lodge_intern_access_tuple(p_project,coalesce(s.requirements,'[]'::jsonb),'{}'::uuid[]) AS tuple_id
            FROM graph g LEFT JOIN scopes s ON s.target=g.upstream
            WHERE g.downstream IN (SELECT id FROM descendants)
        )
        SELECT d.source_id,d.target_id,d.tuple_id FROM desired d
        LEFT JOIN public.access_requirement_contributions c ON c.project_id=p_project
            AND c.target_kind='entity' AND c.target_id=d.target_id AND c.property_name IS NULL
            AND c.source_kind='lineage' AND c.source_id=d.source_id
        WHERE c.tuple_id IS DISTINCT FROM d.tuple_id
        UNION ALL
        SELECT c.source_id,c.target_id,NULL::uuid
        FROM public.access_requirement_contributions c
        WHERE c.project_id=p_project AND c.target_kind='entity' AND c.target_id IN (SELECT id FROM descendants)
          AND c.property_name IS NULL AND c.source_kind='lineage'
          AND NOT EXISTS(SELECT 1 FROM desired d WHERE d.source_id=c.source_id AND d.target_id=c.target_id)
        ORDER BY 1,2
    LOOP
        PERFORM public.lodge_set_access_contributions(p_project,'lineage',edge.source_id,
            jsonb_build_array(jsonb_build_object('target_kind','entity','target_id',edge.target_id,'tuple_id',edge.tuple_id)));
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.refresh_entity_lineage_scope(uuid,uuid[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.entity_lineage_scope_edges_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed text; project record;
BEGIN
    changed:=CASE TG_OP WHEN 'INSERT' THEN 'SELECT * FROM lodge_new_scope_edges'
        WHEN 'DELETE' THEN 'SELECT * FROM lodge_old_scope_edges'
        ELSE 'SELECT * FROM lodge_old_scope_edges UNION ALL SELECT * FROM lodge_new_scope_edges' END;
    FOR project IN EXECUTE 'SELECT d.project_id,array_agg(DISTINCT coalesce(i.logical_asset_id,d.id)) AS roots
        FROM ('||changed||') e JOIN public.entities d ON d.id=e.downstream_id
        LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=d.project_id
            AND i.asset_kind=''entity'' AND i.asset_id=d.id
        WHERE e.upstream_kind=''entity'' AND e.downstream_kind=''entity'' GROUP BY d.project_id ORDER BY d.project_id'
    LOOP
        PERFORM lodge_private.refresh_entity_lineage_scope(project.project_id,project.roots);
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.entity_lineage_scope_edges_changed() FROM PUBLIC;

-- Independent source withdrawals need their own trigger: in a cycle the
-- effective own tuple can stay unchanged until the circular contributions go.
-- Each edge probe is an equality on upstream_id so it stays an index lookup;
-- an IN over a correlated union becomes a filter over every entity edge.
CREATE OR REPLACE FUNCTION lodge_private.entity_lineage_scope_sources_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed text; project record;
BEGIN
    changed:=CASE TG_OP WHEN 'INSERT' THEN 'SELECT * FROM lodge_new_scope_sources'
        WHEN 'DELETE' THEN 'SELECT * FROM lodge_old_scope_sources'
        ELSE 'SELECT * FROM lodge_old_scope_sources UNION ALL SELECT * FROM lodge_new_scope_sources' END;
    FOR project IN EXECUTE 'SELECT c.project_id,array_agg(DISTINCT c.target_id) AS roots FROM ('||changed||') c
        JOIN public.access_tuples t ON t.id=c.tuple_id AND t.project_id=c.project_id
        WHERE c.target_kind=''entity'' AND c.property_name IS NULL AND c.source_kind<>''lineage''
          AND t.scope_requirements<>''[]''::jsonb
          AND (EXISTS(SELECT 1 FROM public.asset_edges e
                  WHERE e.upstream_kind=''entity'' AND e.upstream_id=c.target_id
                    AND e.downstream_kind=''entity'')
              OR EXISTS(SELECT 1 FROM lodge_private.asset_access_instances i
                  JOIN public.asset_edges e ON e.upstream_kind=''entity''
                    AND e.upstream_id=i.asset_id AND e.downstream_kind=''entity''
                  WHERE i.project_id=c.project_id AND i.asset_kind=''entity''
                    AND i.logical_asset_id=c.target_id))
        GROUP BY c.project_id ORDER BY c.project_id'
    LOOP
        PERFORM lodge_private.refresh_entity_lineage_scope(project.project_id,project.roots);
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.entity_lineage_scope_sources_changed() FROM PUBLIC;
