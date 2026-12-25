CREATE OR REPLACE FUNCTION lodge_private.tuple_allows(
    p_project uuid, p_scopes jsonb, p_markings uuid[], p_kind text, p_id text
) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT true
      AND NOT EXISTS (
          SELECT 1 FROM jsonb_array_elements(p_scopes) r(value)
          LEFT JOIN LATERAL (
              SELECT true AS allowed FROM public.access_principal_grants g
              WHERE g.project_id = p_project AND g.principal_kind = p_kind
                AND g.principal_id = p_id
                AND g.dimension_id = (r.value->>'dimension_id')::uuid
              LIMIT 1
          ) dimension_grant ON true
          WHERE jsonb_array_length(r.value->'acceptable_keys') = 0
             OR (dimension_grant.allowed IS NULL AND NOT EXISTS (
              SELECT 1
              FROM unnest(ARRAY(
                  SELECT value::uuid
                  FROM jsonb_array_elements_text(r.value->'acceptable_keys')
              )) wanted(key_id)
              CROSS JOIN LATERAL (
                  SELECT 1 FROM public.access_principal_grants g
                  WHERE g.project_id = p_project AND g.principal_kind = p_kind
                    AND g.principal_id = p_id AND g.key_id = wanted.key_id
                  LIMIT 1
              ) matching_grant
          ))
      )
      AND NOT EXISTS (
          SELECT 1 FROM unnest(p_markings) m(id)
          WHERE NOT EXISTS (
              SELECT 1 FROM public.access_principal_grants g
              WHERE g.project_id = p_project AND g.principal_kind = p_kind
                AND g.principal_id = p_id AND g.key_id = m.id
          )
      );
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_access_changed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    WITH principals AS MATERIALIZED (
        SELECT DISTINCT principal_kind, principal_id
        FROM public.access_principal_grants WHERE project_id = NEW.project_id
    )
    INSERT INTO public.principal_visible_tuples
        (tenant_id, project_id, principal_kind, principal_id, tuple_id)
    SELECT NEW.tenant_id, NEW.project_id, p.principal_kind, p.principal_id, NEW.id
    FROM principals p
    WHERE lodge_private.tuple_allows(
        NEW.project_id, NEW.scope_requirements, NEW.markings, p.principal_kind, p.principal_id
    );
    RETURN NULL;
END
$fn$;
