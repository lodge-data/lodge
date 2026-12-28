-- Hosted-app read versions for projects that link to other projects' records.
--
-- A read of a linked project can return, or be decided by, records and access of
-- the projects its links name. 0907 therefore gave such a project no version at
-- all, so every hosted-app read of it was computed again on every request. Each
-- linked project journals its own inputs, so the version of a read is exact once
-- it is taken over every project the links reach, in either direction.

-- Every project reachable from p_project over cross-project links, itself included.
-- Relationship links are walked as distinct (named project, owning project) pairs
-- of the two endpoint indexes, one index probe per pair however many links share
-- it. A relationship owned by one project may join records of two others: both are
-- paired with the owner, so both are reached.
CREATE OR REPLACE FUNCTION lodge_private.linked_projects(p_project uuid)
RETURNS uuid[] LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    reached uuid[] := ARRAY[p_project];
    pairs_a uuid[];
    pairs_b uuid[];
    grown uuid[];
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.entity_relationships r
                   WHERE r.project_id = p_project
                     AND (r.from_entity_project_id IS NOT NULL
                          OR r.to_entity_project_id IS NOT NULL))
       AND NOT EXISTS (SELECT 1 FROM public.entity_relationships r
                       WHERE r.from_entity_project_id = p_project)
       AND NOT EXISTS (SELECT 1 FROM public.entity_relationships r
                       WHERE r.to_entity_project_id = p_project)
       AND NOT EXISTS (SELECT 1 FROM public.relationship_type_definitions t
                       WHERE (t.from_type_project_id IS NOT NULL
                              OR t.to_type_project_id IS NOT NULL)
                         AND p_project IN (t.project_id, t.from_type_project_id,
                                           t.to_type_project_id)) THEN
        RETURN reached;
    END IF;
    WITH RECURSIVE from_pairs(named, owner) AS (
        (SELECT r.from_entity_project_id, r.project_id FROM public.entity_relationships r
         WHERE r.from_entity_project_id IS NOT NULL
         ORDER BY r.from_entity_project_id, r.project_id LIMIT 1)
        UNION ALL
        SELECT following.named, following.owner FROM from_pairs previous
        CROSS JOIN LATERAL (
            SELECT r.from_entity_project_id AS named, r.project_id AS owner
            FROM public.entity_relationships r
            WHERE r.from_entity_project_id IS NOT NULL
              AND (r.from_entity_project_id, r.project_id) > (previous.named, previous.owner)
            ORDER BY r.from_entity_project_id, r.project_id LIMIT 1) following
    ), to_pairs(named, owner) AS (
        (SELECT r.to_entity_project_id, r.project_id FROM public.entity_relationships r
         WHERE r.to_entity_project_id IS NOT NULL
         ORDER BY r.to_entity_project_id, r.project_id LIMIT 1)
        UNION ALL
        SELECT following.named, following.owner FROM to_pairs previous
        CROSS JOIN LATERAL (
            SELECT r.to_entity_project_id AS named, r.project_id AS owner
            FROM public.entity_relationships r
            WHERE r.to_entity_project_id IS NOT NULL
              AND (r.to_entity_project_id, r.project_id) > (previous.named, previous.owner)
            ORDER BY r.to_entity_project_id, r.project_id LIMIT 1) following
    ), pairs AS (
        SELECT named, owner FROM from_pairs
        UNION SELECT named, owner FROM to_pairs
        UNION SELECT t.from_type_project_id, t.project_id
              FROM public.relationship_type_definitions t
              WHERE t.from_type_project_id IS NOT NULL AND t.project_id IS NOT NULL
        UNION SELECT t.to_type_project_id, t.project_id
              FROM public.relationship_type_definitions t
              WHERE t.to_type_project_id IS NOT NULL AND t.project_id IS NOT NULL
    )
    SELECT array_agg(named), array_agg(owner) INTO pairs_a, pairs_b FROM pairs;
    LOOP
        SELECT array_agg(DISTINCT project_id) INTO grown FROM (
            SELECT unnest(reached) AS project_id
            UNION SELECT p.b FROM unnest(pairs_a, pairs_b) AS p(a, b) WHERE p.a = ANY (reached)
            UNION SELECT p.a FROM unnest(pairs_a, pairs_b) AS p(a, b) WHERE p.b = ANY (reached)
        ) joined;
        EXIT WHEN cardinality(grown) = cardinality(reached);
        reached := grown;
    END LOOP;
    RETURN reached;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.linked_projects(uuid) FROM PUBLIC;

-- The version a viewer-keyed hosted-app read is computed at, or NULL when the
-- read must be computed every time. Taken over every project the read's links
-- reach (one project when it has none), so it is NULL when any of them
--   * is FERPA-protected or carries IRB or export-control metadata,
--   * belongs to another tenant, or
--   * was written by this transaction,
-- and when more than 32 projects are linked together, where any change among them
-- would keep every entry stale. The set itself is part of the version: a link that
-- joins another project changes it even though that project journals the write.
CREATE OR REPLACE FUNCTION public.lodge_public_app_read_fence(p_project uuid, p_inputs text[])
RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    members uuid[] := lodge_private.linked_projects(p_project);
    governed record;
    versions jsonb;
    current_xact bigint := (pg_current_xact_id_if_assigned()::text)::bigint;
BEGIN
    IF cardinality(members) > 32 THEN
        RETURN NULL;
    END IF;
    SELECT count(*) AS found,
           count(DISTINCT coalesce(p.tenant_id::text, '')) AS tenants,
           bool_or(coalesce(p.ferpa_protected, false)
                   OR coalesce(p.irb_metadata, 'null'::jsonb) <> 'null'::jsonb
                   OR coalesce(p.export_controls, 'null'::jsonb) <> 'null'::jsonb) AS controlled
      INTO governed FROM public.projects p WHERE p.id = ANY (members);
    IF governed.found <> cardinality(members) OR governed.tenants <> 1 OR governed.controlled THEN
        RETURN NULL;
    END IF;
    IF current_xact IS NOT NULL AND EXISTS (
        SELECT 1 FROM lodge_private.read_input_changes
        WHERE project_id = ANY (members) AND xact_id = current_xact
    ) THEN
        RETURN NULL;
    END IF;
    SELECT jsonb_agg(jsonb_build_array(p.id, p.active_entity_graph_revision_id,
                                       coalesce(journal.versions, '')) ORDER BY p.id)
      INTO versions
      FROM public.projects p
      LEFT JOIN LATERAL (
        SELECT string_agg(v.input || '=' || v.top || '.' || v.changes, ',' ORDER BY v.input)
               AS versions
        FROM (SELECT input, max(id) AS top, count(*) AS changes
              FROM lodge_private.read_input_changes
              WHERE project_id = p.id AND input = ANY (p_inputs)
              GROUP BY input) v
      ) journal ON TRUE
     WHERE p.id = ANY (members);
    RETURN encode(public.digest(convert_to(jsonb_build_array(
        'public-app-read-v2', p_project, versions)::text, 'UTF8'), 'sha256'), 'hex');
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_public_app_read_fence(uuid, text[]) FROM PUBLIC;

DO $grants$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_public_app_read_fence(uuid, text[]) TO lodge_app;
    END IF;
END $grants$;
