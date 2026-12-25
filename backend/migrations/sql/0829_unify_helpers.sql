-- Unifying dimensions: one tenant dimension replaces several project dimensions.
--
-- Every reference is rewritten in place and set-based. Tuples keep their
-- identifiers (so no record is touched); two tuples that become identical stay
-- as two rows, the second under a fingerprint suffixed with its identifier,
-- because deleting one would mean repointing every record that uses it.

-- @step
CREATE TABLE IF NOT EXISTS lodge_private.access_vocabulary_unifications (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    survivor_id uuid NOT NULL,
    merged_ids uuid[] NOT NULL,
    tenant_key text NOT NULL,
    project_ids uuid[] NOT NULL,
    actor_id uuid NOT NULL,
    counts jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE lodge_private.access_vocabulary_unifications ENABLE ROW LEVEL SECURITY;

-- Replace every string in a document that is a key of `p_map` by its value.
-- @step
CREATE OR REPLACE FUNCTION lodge_private.remap_ids(p_doc jsonb, p_map jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    CASE jsonb_typeof(p_doc)
        WHEN 'string' THEN
            RETURN coalesce(to_jsonb(p_map->>(p_doc #>> '{}')), p_doc);
        WHEN 'array' THEN
            RETURN coalesce((SELECT jsonb_agg(lodge_private.remap_ids(e.value, p_map) ORDER BY e.ord)
                             FROM jsonb_array_elements(p_doc) WITH ORDINALITY e(value, ord)),
                            '[]'::jsonb);
        WHEN 'object' THEN
            RETURN coalesce((SELECT jsonb_object_agg(e.key, lodge_private.remap_ids(e.value, p_map))
                             FROM jsonb_each(p_doc) e), '{}'::jsonb);
        ELSE
            RETURN p_doc;
    END CASE;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.remap_ids(jsonb, jsonb) FROM PUBLIC;

-- A requirement as `lodge_intern_access_tuple` normalizes it, after remapping.
-- @step
CREATE OR REPLACE FUNCTION lodge_private.remap_requirement(
    p_scopes jsonb, p_markings uuid[], p_dimensions jsonb, p_keys jsonb,
    OUT scopes jsonb, OUT markings uuid[], OUT fingerprint text
) LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    SELECT coalesce(jsonb_agg(requirement ORDER BY requirement::text), '[]'::jsonb) INTO scopes
    FROM (
        SELECT DISTINCT jsonb_build_object(
            'dimension_id', coalesce(p_dimensions->>(value->>'dimension_id'), value->>'dimension_id'),
            'acceptable_keys', (
                SELECT coalesce(jsonb_agg(key ORDER BY key), '[]'::jsonb)
                FROM (SELECT DISTINCT coalesce(p_keys->>item, item)::uuid AS key
                      FROM jsonb_array_elements_text(value->'acceptable_keys') item) keys
            )
        ) AS requirement
        FROM jsonb_array_elements(p_scopes)
    ) normalized;
    SELECT ARRAY(SELECT DISTINCT coalesce(p_keys->>m::text, m::text)::uuid
                 FROM unnest(p_markings) m ORDER BY 1) INTO markings;
    fingerprint := encode(sha256(convert_to(
        jsonb_build_object('scopes', scopes, 'markings', markings)::text, 'UTF8')), 'hex');
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.remap_requirement(jsonb, uuid[], jsonb, jsonb) FROM PUBLIC;

-- Move every foreign key that points at a merged key or dimension to its replacement.
-- @step
CREATE OR REPLACE FUNCTION lodge_private.unify_follow_references(p_dimensions jsonb, p_keys jsonb)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    reference record;
BEGIN
    FOR reference IN
        SELECT c.conrelid::regclass::text AS child, a.attname AS column_name,
               c.confrelid = 'public.access_keys'::regclass AS is_key
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1
          AND c.confrelid IN ('public.access_keys'::regclass, 'public.access_dimensions'::regclass)
          AND c.conrelid NOT IN ('public.access_keys'::regclass,
                                 'public.access_principal_grants'::regclass,
                                 'public.access_key_authorities'::regclass,
                                 'public.access_dimension_names'::regclass)
    LOOP
        EXECUTE format(
            'UPDATE %s SET %I = (CASE WHEN $1 ? %I::text THEN ($1->>%I::text)::uuid ELSE %I END) '
            'WHERE $1 ? %I::text',
            reference.child, reference.column_name, reference.column_name, reference.column_name,
            reference.column_name, reference.column_name)
        USING CASE WHEN reference.is_key THEN p_keys ELSE p_dimensions END;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.unify_follow_references(jsonb, jsonb) FROM PUBLIC;
