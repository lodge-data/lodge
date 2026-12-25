-- Options saved before `match` existed omit it. Read that as "all" on both
-- sides so an unchanged old option still equals its re-saved form.
CREATE OR REPLACE FUNCTION lodge_private.classification_widens(p_old jsonb, p_new jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $fn$
    SELECT p_old->>'kind'='classification' AND p_new->>'kind'='classification'
        AND (p_old-'scopes')=(p_new-'scopes')
        AND jsonb_typeof(p_old->'scopes')='array' AND jsonb_typeof(p_new->'scopes')='array'
        AND jsonb_array_length(p_old->'scopes')=jsonb_array_length(p_new->'scopes')
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(p_old->'scopes') WITH ORDINALITY o(scope,position)
            JOIN jsonb_array_elements(p_new->'scopes') WITH ORDINALITY n(scope,position)
                ON n.position=o.position
            WHERE (o.scope-'values') IS DISTINCT FROM (n.scope-'values')
               OR (o.scope->'values' IS DISTINCT FROM n.scope->'values' AND (
                    coalesce(n.scope->>'match','any')<>'any'
                    OR o.scope->'values'->>'source' IS DISTINCT FROM 'alternatives'
                    OR n.scope->'values'->>'source' IS DISTINCT FROM 'alternatives'
                    OR jsonb_typeof(o.scope->'values'->'any_of') IS DISTINCT FROM 'array'
                    OR jsonb_typeof(n.scope->'values'->'any_of') IS DISTINCT FROM 'array'
                    OR EXISTS (
                        SELECT 1 FROM jsonb_array_elements(o.scope->'values'->'any_of') old_option
                        WHERE NOT EXISTS (
                            SELECT 1 FROM jsonb_array_elements(n.scope->'values'->'any_of')
                                new_option
                            WHERE new_option || jsonb_build_object(
                                    'match', coalesce(new_option->>'match', 'all'))
                                = old_option || jsonb_build_object(
                                    'match', coalesce(old_option->>'match', 'all')))))))
$fn$;
