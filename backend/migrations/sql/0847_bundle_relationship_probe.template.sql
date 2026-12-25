-- Definer probe of the bundles that hold given relationship ids (revision 0847).
--
-- Bundle reads find their bundles by relationship id through the GIN index on
-- relationship_ids. Array containment is not leakproof, so under row-level
-- security Postgres may not use it as an index condition: each probe filtered
-- every bundle of the project instead, once per requested id. This probe runs
-- as the owner so the index answers it, and returns bundle ids only. Callers
-- read the bundles themselves by primary key under their own policies, so the
-- probe widens nothing they can see. It answers only for a project of the
-- caller's organization that the caller reads, or for a system worker.
CREATE OR REPLACE FUNCTION public.lodge_bundles_holding_relationships(
    p_project uuid, p_tenant uuid, p_ids uuid[]
) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT DISTINCT matched.bundle_id
    FROM unnest(p_ids) AS wanted(id)
    CROSS JOIN LATERAL (
        SELECT bundle.bundle_id FROM public.tabular_relationship_bundles bundle
        WHERE bundle.relationship_ids @> ARRAY[wanted.id]
          AND bundle.project_id = p_project
          AND (bundle.tenant_id = p_tenant OR (p_tenant IS NULL AND bundle.tenant_id IS NULL))
        OFFSET 0
    ) matched
    WHERE (SELECT public.lodge_access_scope(p_project)) IS NOT NULL
      AND (__PRIVILEGED__ OR p_project = ANY (__READABLE__))
$fn$;
REVOKE ALL ON FUNCTION public.lodge_bundles_holding_relationships(uuid, uuid, uuid[]) FROM PUBLIC;
DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_bundles_holding_relationships(uuid, uuid, uuid[])
            TO lodge_app;
    END IF;
END
$grant$;
