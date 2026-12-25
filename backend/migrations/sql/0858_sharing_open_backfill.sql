-- Items opened before 0858 left their viewing key with no holder. Give each
-- such key to its item's audience where a requirement still in use names it,
-- so the outputs made from those items open again.
--
-- A source is open when its item carries no restriction of its own and no
-- managed rule grants its viewing key. A requirement names the key when one of
-- its scope requirements accepts it; such a tuple is in use when any row that
-- records an access requirement points at it. Keys nothing requires are left
-- without holders, which costs no one access. The audience is the one the
-- item's folder admits: an item in a restricted folder other than Former
-- members, or one whose item cannot be found, stays closed.
DO $backfill$
BEGIN
    CREATE TEMP TABLE sharing_open_backfill ON COMMIT DROP AS
    WITH decided AS (
        SELECT DISTINCT ON (d.project_id, d.source_id) d.project_id, d.source_id,
               d.target_kind, d.target_id
        FROM lodge_private.access_sharing_decisions d
        ORDER BY d.project_id, d.source_id, d.recorded_at DESC
    ), sources AS (
        SELECT n.project_id, s.source_id, n.dimension_id, k.id AS key_id,
               d.target_kind, d.target_id
        FROM public.access_dimension_names n
        CROSS JOIN LATERAL (SELECT substr(n.name, 9)::uuid AS source_id) s
        JOIN public.access_dimensions ad ON ad.id = n.dimension_id AND ad.project_id = n.project_id
        JOIN public.access_keys k ON k.dimension_id = n.dimension_id AND k.value = 'admitted'
        LEFT JOIN decided d ON d.project_id = n.project_id AND d.source_id = s.source_id
        WHERE n.name ~ '^sharing_[0-9a-f]{32}$'
        UNION ALL
        SELECT a.project_id, a.policy_id, a.dimension_id, a.key_id,
               a.source_snapshot->>'asset_kind',
               lodge_private.logical_access_target(a.project_id, a.source_snapshot->>'asset_kind',
                   (a.source_snapshot->>'asset_id')::uuid)
        FROM lodge_private.access_retirement_sources a
        WHERE a.source_kind = 'audience_policy' AND a.dimension_id IS NOT NULL
          AND a.key_id IS NOT NULL
    ), granted AS (
        SELECT DISTINCT r.project_id, replace(split_part(r.managed_for, ':', 2), '-', '') AS source,
               (scope->>'dimension_id')::uuid AS dimension_id
        FROM public.access_rules r
        CROSS JOIN LATERAL jsonb_array_elements(coalesce(r.definition->'scopes', '[]'::jsonb)) scope
        WHERE r.kind = 'grant' AND split_part(r.managed_for, ':', 1) IN ('sharing', 'audience')
    ), opened AS (
        SELECT s.* FROM sources s
        WHERE s.target_kind IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.access_requirement_contributions c
            WHERE c.project_id = s.project_id AND c.source_kind = 'direct'
              AND c.source_id = s.source_id
        ) AND NOT EXISTS (
            SELECT 1 FROM granted g
            WHERE g.project_id = s.project_id AND g.dimension_id = s.dimension_id
              AND g.source = replace(s.source_id::text, '-', '')
        )
    ), naming AS MATERIALIZED (
        SELECT o.project_id, o.source_id, t.id AS tuple_id
        FROM opened o
        JOIN public.access_tuples t ON t.project_id = o.project_id
         AND t.scope_requirements @> jsonb_build_array(jsonb_build_object(
            'dimension_id', o.dimension_id::text,
            'acceptable_keys', jsonb_build_array(o.key_id::text)))
    ), candidates AS MATERIALIZED (
        SELECT DISTINCT tuple_id FROM naming
    ), in_use AS (
        SELECT c.tuple_id FROM public.access_requirement_contributions c JOIN candidates USING (tuple_id)
        UNION SELECT c.tuple_id FROM lodge_private.operation_rule_contributions c
            JOIN candidates USING (tuple_id)
        UNION SELECT c.tuple_id FROM lodge_private.property_rule_contributions c
            JOIN candidates USING (tuple_id)
        UNION SELECT c.tuple_id FROM lodge_private.history_operation_requirements c
            JOIN candidates USING (tuple_id)
        UNION SELECT c.tuple_id FROM lodge_private.classification_instance_effects c
            JOIN candidates USING (tuple_id)
        UNION SELECT c.tuple_id FROM lodge_private.sealed_requirements c
            JOIN candidates USING (tuple_id)
        UNION SELECT c.access_tuple_id FROM public.access_aggregate_releases c
            JOIN candidates ON candidates.tuple_id = c.access_tuple_id
        UNION SELECT e.read_tuple FROM lodge_private.pipeline_snapshot_evidence e
            JOIN candidates ON candidates.tuple_id = e.read_tuple
        UNION SELECT e.export_tuple FROM lodge_private.pipeline_snapshot_evidence e
            JOIN candidates ON candidates.tuple_id = e.export_tuple
    ), used AS MATERIALIZED (
        SELECT DISTINCT n.project_id, n.source_id FROM naming n JOIN in_use u USING (tuple_id)
    )
    SELECT o.project_id, o.source_id, o.dimension_id, c.capability
    FROM opened o
    JOIN used USING (project_id, source_id)
    CROSS JOIN LATERAL (
        SELECT lodge_private.sharing_open_capability(o.project_id, o.target_kind, o.target_id)
            AS capability
    ) c
    WHERE c.capability IS NOT NULL;

    PERFORM lodge_private.open_sharing_key(b.project_id, b.source_id, b.dimension_id, b.capability, NULL)
    FROM sharing_open_backfill b;

    -- One full refresh per project gives every reader each key in one write.
    INSERT INTO public.access_work(tenant_id, project_id, kind)
    SELECT p.tenant_id, p.id, 'principal'
    FROM public.projects p
    WHERE p.id IN (SELECT project_id FROM sharing_open_backfill)
    ON CONFLICT DO NOTHING;
END
$backfill$;
