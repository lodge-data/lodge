-- The shared lineage step has no access writer or grant power. Adapters retain
-- their own payload: markings transport keys; subject policies transport facts.
CREATE FUNCTION lodge_private.access_lineage_next(p_project uuid,p_kind text,p_target uuid,p_property text)
RETURNS TABLE(edge_id uuid,project_id uuid,target_kind text,target_id uuid,property_name text)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT e.id,downstream.project_id,e.downstream_kind,
        coalesce(instance.logical_asset_id,e.downstream_id),
        CASE WHEN p_property='' THEN '' ELSE coalesce(lodge_private.marking_locator_property(e.downstream_locator),'') END
    FROM public.projects project JOIN public.asset_edges e ON e.tenant_id IS NOT DISTINCT FROM project.tenant_id
        AND e.upstream_kind=p_kind
    JOIN LATERAL (
        SELECT p_target AS id
        UNION SELECT i.asset_id FROM lodge_private.asset_access_instances i
        WHERE i.project_id=project.id AND i.asset_kind=p_kind AND i.logical_asset_id=p_target
    ) upstream ON upstream.id=e.upstream_id
    LEFT JOIN LATERAL (
        SELECT a.project_id,a.tenant_id FROM public.entities a
        WHERE e.downstream_kind='entity' AND a.id=e.downstream_id
        UNION ALL SELECT a.project_id,a.tenant_id FROM public.entity_relationships a
        WHERE e.downstream_kind='relationship' AND a.id=e.downstream_id
    ) downstream ON downstream.tenant_id IS NOT DISTINCT FROM project.tenant_id
    LEFT JOIN lodge_private.asset_access_instances instance ON instance.project_id=downstream.project_id
        AND instance.asset_kind=e.downstream_kind AND instance.asset_id=e.downstream_id
    WHERE project.id=p_project AND p_kind IN ('entity','relationship')
      AND e.downstream_kind IN ('entity','relationship')
      AND (p_property='' OR lodge_private.marking_locator_property(e.locator) IS NULL
          OR lodge_private.marking_locator_property(e.locator)=p_property)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.access_lineage_next(uuid,text,uuid,text) FROM PUBLIC;

-- UNION deduplicates states and exact supporting edges, never complete paths.
-- A cycle cannot support itself after every independent seed is withdrawn.
CREATE FUNCTION lodge_private.marking_generation_walk(p_root uuid)
RETURNS TABLE(project_id uuid,target_kind text,target_id uuid,property_name text,key_id uuid,
    operation text,edge_id uuid,copied_source_id uuid)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH RECURSIVE root_evidence AS (
        SELECT p.marking_id FROM lodge_private.marking_source_provenance p WHERE p.source_id=p_root
        UNION ALL
        SELECT (h.source_snapshot#>>'{provenance,marking_id}')::uuid
        FROM lodge_private.access_source_heads h WHERE h.adapter='marking' AND h.root_source_id=p_root
          AND h.source_snapshot->>'source_deleted'='true'
          AND NOT EXISTS(SELECT 1 FROM lodge_private.steward_markings a WHERE a.id=p_root)
          AND NOT EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p WHERE p.source_id=p_root)
    ), seeds AS (
        SELECT a.project_id,a.target_kind,a.target_id,a.property_name,a.key_id,operation
        FROM lodge_private.steward_markings a
        CROSS JOIN LATERAL unnest(array_prepend(NULL::text,lodge_private.marking_effective_operations(a.id))) operation
        WHERE a.id=p_root AND lodge_private.marking_source_survives(a.id)
        UNION
        SELECT a.project_id,a.target_kind,a.target_id,a.property_name,a.key_id,
            CASE WHEN floor.control_only THEN NULL::text ELSE floor.operation END
        FROM lodge_private.steward_markings a
        JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id AND p.root_source_id=p_root
        JOIN lodge_private.marking_source_transfers t ON t.copied_source_id=a.id
        JOIN lodge_private.sealed_requirements floor ON floor.project_id=a.project_id AND floor.key_id=a.key_id
            AND floor.target_kind=a.target_kind AND floor.target_id=a.target_id AND floor.property_name=a.property_name
            AND floor.removed_at IS NULL AND ((floor.control_only AND floor.assignment_id=a.id)
                OR (NOT floor.control_only AND floor.operation=ANY(a.operations)))
    ), walk(project_id,target_kind,target_id,property_name,key_id,operation,edge_id,copied_source_id) AS (
        SELECT s.*,NULL::uuid,NULL::uuid FROM seeds s
        UNION
        SELECT next.project_id,next.target_kind,next.target_id,next.property_name,next.key_id,
            previous.operation,next.edge_id,next.copied_source_id
        FROM walk previous
        JOIN public.access_keys key ON key.project_id=previous.project_id AND key.id=previous.key_id
        CROSS JOIN root_evidence root
        CROSS JOIN LATERAL (
            SELECT edge.project_id,edge.target_kind,edge.target_id,edge.property_name,
                CASE WHEN edge.project_id=previous.project_id THEN previous.key_id
                    WHEN key.sealed THEN mapping.sealed_key ELSE mapping.plain_key END AS key_id,
                edge.edge_id,NULL::uuid AS copied_source_id
            FROM lodge_private.access_lineage_next(previous.project_id,previous.target_kind,
                previous.target_id,previous.property_name) edge
            LEFT JOIN lodge_private.legacy_marking_keys mapping ON mapping.project_id=edge.project_id
                AND mapping.marking_id=root.marking_id
            WHERE key.propagates
            UNION ALL
            SELECT child.project_id,child.target_kind,child.target_id,child.property_name,child.key_id,
                NULL::uuid,child.id
            FROM lodge_private.steward_markings parent
            JOIN lodge_private.marking_source_provenance p ON p.source_id=parent.id AND p.root_source_id=p_root
            JOIN lodge_private.marking_source_transfers transfer ON transfer.source_id=parent.id
            JOIN lodge_private.steward_markings child ON child.id=transfer.copied_source_id
                AND child.project_id=parent.project_id AND child.key_id=parent.key_id
                AND child.target_kind=parent.target_kind AND child.property_name=parent.property_name
                AND child.removed_at IS NULL
            WHERE parent.project_id=previous.project_id AND parent.target_kind=previous.target_kind
                AND parent.target_id=previous.target_id AND parent.property_name=previous.property_name
                AND parent.key_id=previous.key_id
        ) next
    ) SELECT * FROM walk
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_generation_walk(uuid) FROM PUBLIC;
