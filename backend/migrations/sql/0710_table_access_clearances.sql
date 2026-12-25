-- The table reader drops columns whose markings the reader lacks. Grants are
-- private to the governance workers, so the reader asks for its own clearances
-- through this definer, which answers only for the transaction's principal.
CREATE FUNCTION lodge_principal_cleared_markings(p_project uuid DEFAULT NULL) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT DISTINCT g.key_id
    FROM public.access_principal_grants g
    JOIN public.access_keys k ON k.id = g.key_id
    JOIN public.access_dimensions d ON d.id = k.dimension_id AND d.kind = 'marking'
    WHERE public.lodge_has_access_principal()
      AND g.principal_kind = current_setting('lodge.principal_kind', true)
      AND g.principal_id = current_setting('lodge.principal_id', true)
      AND (p_project IS NULL OR g.project_id = p_project)
      AND (
          g.tenant_id IS NOT DISTINCT FROM NULLIF(current_setting('lodge.tenant_id', true), '')::uuid
          OR (g.tenant_id IS NULL AND g.project_id IN (
              SELECT id FROM public.projects WHERE tenant_id IS NULL
          ))
      )
$fn$;
REVOKE ALL ON FUNCTION lodge_principal_cleared_markings(uuid) FROM PUBLIC;

-- A table copy (archive, restore) must not silently drop rows. It is complete
-- when the project has no access tuple the caller cannot see.
CREATE FUNCTION lodge_project_copy_complete(p_project uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.projects p
        WHERE p.id = p_project
          AND (
              COALESCE(current_setting('lodge.tenant_id', true), '') = ''
              OR p.tenant_id IS NULL
              OR p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid
          )
    ) AND NOT EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE t.project_id = p_project AND NOT EXISTS (
            SELECT 1 FROM public.principal_visible_tuples v
            WHERE v.tuple_id = t.id
              AND v.principal_kind = NULLIF(current_setting('lodge.principal_kind', true), '')
              AND v.principal_id = NULLIF(current_setting('lodge.principal_id', true), '')
        )
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_project_copy_complete(uuid) FROM PUBLIC;
