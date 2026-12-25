-- Tenant-wide guards: the access functions switch from "same project" to "same tenant".


CREATE OR REPLACE FUNCTION public.lodge_access_dimension_is_system(p_key text) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog AS $fn$
    SELECT public.lodge_access_local_key(p_key) = 'lodge_system'
        OR public.lodge_access_local_key(p_key) = 'library_former_members'
        OR public.lodge_access_local_key(p_key) LIKE 'sharing\_%'
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_access_validate() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid;
    dimension public.access_dimensions%ROWTYPE;
    requirement jsonb;
    key_value uuid;
    rewriting boolean := public.lodge_access_vocabulary_rewrite();
BEGIN
    IF TG_OP='UPDATE' AND public.lodge_project_tenant_restamp(to_jsonb(OLD),to_jsonb(NEW)) THEN RETURN NEW; END IF;
    IF TG_OP = 'UPDATE' AND (
        NEW.id IS DISTINCT FROM OLD.id OR NEW.project_id IS DISTINCT FROM OLD.project_id
        OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
    ) THEN
        RAISE EXCEPTION 'access configuration identity is immutable' USING ERRCODE = '23514';
    END IF;
    SELECT p.tenant_id INTO STRICT tenant FROM public.projects p WHERE p.id = NEW.project_id;
    PERFORM public.lodge_access_lock_scope(coalesce(tenant, NEW.project_id));
    IF NEW.tenant_id IS DISTINCT FROM tenant THEN
        RAISE EXCEPTION 'access configuration must belong to its project tenant'
            USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'access_dimensions' THEN
        IF TG_OP = 'UPDATE' AND (NEW.kind <> OLD.kind OR NEW.key <> OLD.key) AND NOT rewriting THEN
            RAISE EXCEPTION 'access dimension identity is immutable' USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_keys' THEN
        IF TG_OP = 'UPDATE' AND (
            NEW.dimension_id <> OLD.dimension_id OR NEW.value <> OLD.value
        ) AND NOT rewriting THEN
            RAISE EXCEPTION 'access key identity is immutable' USING ERRCODE = '23514';
        END IF;
        SELECT * INTO STRICT dimension FROM public.access_dimensions WHERE id = NEW.dimension_id;
        IF NOT public.lodge_access_in_scope(dimension.tenant_id, dimension.project_id, NEW.project_id)
           OR NOT (dimension.project_id = NEW.project_id
                   OR public.lodge_access_dimension_in_project(NEW.dimension_id, NEW.project_id)) THEN
            RAISE EXCEPTION 'access key must belong to its dimension project'
                USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_tuples' THEN
        IF TG_OP = 'UPDATE' AND NOT rewriting THEN
            RAISE EXCEPTION 'access tuples are immutable' USING ERRCODE = '23514';
        END IF;
        IF jsonb_typeof(NEW.scope_requirements) <> 'array' THEN
            RAISE EXCEPTION 'scope requirements must be an array' USING ERRCODE = '23514';
        END IF;
        FOR requirement IN SELECT value FROM jsonb_array_elements(NEW.scope_requirements) LOOP
            IF jsonb_typeof(requirement) <> 'object'
               OR NOT (requirement ? 'dimension_id' AND requirement ? 'acceptable_keys')
               OR jsonb_typeof(requirement->'acceptable_keys') <> 'array'
               OR (SELECT count(*) FROM jsonb_object_keys(requirement)) <> 2 THEN
                RAISE EXCEPTION 'invalid access scope requirement' USING ERRCODE = '23514';
            END IF;
            SELECT * INTO STRICT dimension FROM public.access_dimensions
                WHERE id = (requirement->>'dimension_id')::uuid;
            IF NOT public.lodge_access_in_scope(dimension.tenant_id, dimension.project_id, NEW.project_id)
               OR dimension.kind <> 'scope' THEN
                RAISE EXCEPTION 'invalid scope dimension' USING ERRCODE = '23514';
            END IF;
            FOR key_value IN
                SELECT value::uuid FROM jsonb_array_elements_text(requirement->'acceptable_keys')
            LOOP
                IF key_value IS NULL OR NOT EXISTS (
                    SELECT 1 FROM public.access_keys k
                    WHERE k.id = key_value AND k.dimension_id = dimension.id
                ) THEN
                    RAISE EXCEPTION 'scope key does not belong to its dimension'
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
        END LOOP;
        IF EXISTS (
            SELECT 1 FROM unnest(NEW.markings) m(id)
            LEFT JOIN public.access_keys k ON k.id = m.id
            LEFT JOIN public.access_dimensions d ON d.id = k.dimension_id
            WHERE k.id IS NULL OR d.kind <> 'marking'
               OR NOT public.lodge_access_in_scope(d.tenant_id, d.project_id, NEW.project_id)
        ) THEN
            RAISE EXCEPTION 'invalid marking clearance requirement' USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_principal_grants' THEN
        IF NEW.dimension_id IS NOT NULL AND (
            NOT EXISTS (
                SELECT 1 FROM public.access_dimensions d
                WHERE d.id = NEW.dimension_id AND d.kind = 'scope'
                  AND public.lodge_access_in_scope(d.tenant_id, d.project_id, NEW.project_id)
            ) OR NOT public.lodge_access_dimension_in_project(NEW.dimension_id, NEW.project_id)
        ) THEN
            RAISE EXCEPTION 'whole-dimension grants require a scope dimension in the project'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.key_id IS NOT NULL AND (
            NOT EXISTS (
                SELECT 1 FROM public.access_keys k WHERE k.id = NEW.key_id
                  AND public.lodge_access_in_scope(k.tenant_id, k.project_id, NEW.project_id)
            ) OR NOT public.lodge_access_key_in_project(NEW.key_id, NEW.project_id)
        ) THEN
            RAISE EXCEPTION 'grant key must belong to the project' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_private.tuple_allows_in_scope(
    p_scope uuid, p_scopes jsonb, p_markings uuid[], p_kind text, p_id text
) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    -- `p_scope` is the tenant, or the project when it has none. Grants and tuples of
    -- one scope are one set, whichever project made them.
    SELECT true
      AND NOT EXISTS (
          SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(p_scopes) = 'array' THEN p_scopes ELSE '[]'::jsonb END) r(value)
          LEFT JOIN LATERAL (
              SELECT true AS allowed FROM public.access_principal_grants g
              WHERE coalesce(g.tenant_id, g.project_id) = p_scope
                AND g.principal_kind = p_kind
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
                  WHERE coalesce(g.tenant_id, g.project_id) = p_scope
                    AND g.principal_kind = p_kind
                    AND g.principal_id = p_id AND g.key_id = wanted.key_id
                  LIMIT 1
              ) matching_grant
          ))
      )
      AND NOT EXISTS (
          SELECT 1 FROM unnest(p_markings) m(id)
          WHERE NOT EXISTS (
              SELECT 1 FROM public.access_principal_grants g
              WHERE coalesce(g.tenant_id, g.project_id) = p_scope
                AND g.principal_kind = p_kind
                AND g.principal_id = p_id AND g.key_id = m.id
          )
      );
$fn$;

REVOKE ALL ON FUNCTION lodge_private.tuple_allows_in_scope(uuid, jsonb, uuid[], text, text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.tuple_allows(
    p_project uuid, p_scopes jsonb, p_markings uuid[], p_kind text, p_id text
) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT lodge_private.tuple_allows_in_scope(
        public.lodge_access_scope(p_project), p_scopes, p_markings, p_kind, p_id)
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_refresh_access_visibility(p_project uuid, p_kind text, p_id text)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    scope uuid := public.lodge_access_scope(p_project);
    held_keys uuid[];
    held_dimensions uuid[];
    patterns jsonb[];
    grant_count bigint;
BEGIN
    -- Serializes grant replacements and tuple creation for the vocabulary
    -- scope. The lock lives for the whole transaction, so a concurrent
    -- revocation cannot leave a stale visibility row behind after either
    -- transaction commits.
    PERFORM public.lodge_access_lock_scope(scope);
    DELETE FROM public.principal_visible_tuples
        WHERE principal_kind = p_kind AND principal_id = p_id
          AND coalesce(tenant_id, project_id) = scope;
    -- A tuple can admit the person only if it requires something they hold, so
    -- only tuples that name one of their keys or dimensions are evaluated. The
    -- scope holds the tuples of every project; this keeps one person's refresh
    -- from reading all of them.
    -- Past this many grants, testing every tuple against the person's grants (which the
    -- grant index answers) costs less than building one lookup pattern per grant.
    SELECT count(*) INTO grant_count FROM public.access_principal_grants g
    WHERE coalesce(g.tenant_id, g.project_id) = scope
      AND g.principal_kind = p_kind AND g.principal_id = p_id;
    IF grant_count > 100 THEN
        INSERT INTO public.principal_visible_tuples
            (tenant_id, project_id, principal_kind, principal_id, tuple_id)
        SELECT t.tenant_id, t.project_id, p_kind, p_id, t.id
        FROM public.access_tuples t
        WHERE (t.tenant_id = scope OR (t.tenant_id IS NULL AND t.project_id = scope))
          AND lodge_private.tuple_allows_in_scope(
              scope, t.scope_requirements, t.markings, p_kind, p_id);
    ELSE
        SELECT coalesce(array_agg(DISTINCT g.key_id) FILTER (WHERE g.key_id IS NOT NULL), '{}'),
               coalesce(array_agg(DISTINCT g.dimension_id)
                        FILTER (WHERE g.dimension_id IS NOT NULL), '{}')
        INTO held_keys, held_dimensions
        FROM public.access_principal_grants g
        WHERE coalesce(g.tenant_id, g.project_id) = scope
          AND g.principal_kind = p_kind AND g.principal_id = p_id;
        patterns := ARRAY(
            SELECT jsonb_build_array(jsonb_build_object('dimension_id', d::text))
            FROM unnest(held_dimensions) d
        ) || ARRAY(
            SELECT jsonb_build_array(jsonb_build_object('acceptable_keys', jsonb_build_array(k::text)))
            FROM unnest(held_keys) k
        );
        INSERT INTO public.principal_visible_tuples
            (tenant_id, project_id, principal_kind, principal_id, tuple_id)
        SELECT t.tenant_id, t.project_id, p_kind, p_id, t.id
        FROM public.access_tuples t
        WHERE (t.tenant_id = scope OR (t.tenant_id IS NULL AND t.project_id = scope))
          AND (t.markings && held_keys OR t.scope_requirements @> ANY (patterns))
          AND lodge_private.tuple_allows_in_scope(
              scope, t.scope_requirements, t.markings, p_kind, p_id);
    END IF;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_access_changed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    scope uuid := coalesce(NEW.tenant_id, NEW.project_id);
    required_keys uuid[];
    required_dimensions uuid[];
BEGIN
    SELECT coalesce(array_agg(DISTINCT key_id), '{}') INTO required_keys FROM (
        SELECT unnest(NEW.markings) AS key_id
        UNION
        SELECT value::uuid FROM jsonb_array_elements(NEW.scope_requirements) r(item),
            jsonb_array_elements_text(r.item->'acceptable_keys') value
    ) keys;
    SELECT coalesce(array_agg(DISTINCT (item->>'dimension_id')::uuid), '{}')
        INTO required_dimensions FROM jsonb_array_elements(NEW.scope_requirements) r(item);
    -- A principal can see the tuple only by holding something it requires, so
    -- only principals holding one of its keys or dimensions are evaluated.
    WITH principals AS MATERIALIZED (
        SELECT DISTINCT g.principal_kind, g.principal_id
        FROM public.access_principal_grants g
        WHERE coalesce(g.tenant_id, g.project_id) = scope
          AND (g.key_id = ANY(required_keys) OR g.dimension_id = ANY(required_dimensions))
    )
    INSERT INTO public.principal_visible_tuples
        (tenant_id, project_id, principal_kind, principal_id, tuple_id)
    SELECT NEW.tenant_id, NEW.project_id, p.principal_kind, p.principal_id, NEW.id
    FROM principals p
    WHERE lodge_private.tuple_allows_in_scope(
        scope, NEW.scope_requirements, NEW.markings, p.principal_kind, p.principal_id
    );
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_combine_access_tuples(p_project uuid, p_tuples uuid[])
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    requirements jsonb;
    markings uuid[];
    expected integer;
    found integer;
    shared uuid;
BEGIN
    SELECT count(DISTINCT value) INTO expected FROM unnest(p_tuples) value WHERE value IS NOT NULL;
    IF expected = 0 THEN
        RETURN NULL;
    END IF;
    -- Inputs combine when they share the project's vocabulary scope: its
    -- tenant, or the project itself when it has none.
    SELECT count(*) INTO found FROM public.access_tuples
        WHERE id = ANY(p_tuples) AND public.lodge_access_in_scope(tenant_id, project_id, p_project);
    IF found <> expected THEN
        RAISE EXCEPTION 'invalid access requirement references' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM public.access_tuples
               WHERE id = ANY(p_tuples) AND project_id <> p_project) THEN
        PERFORM lodge_private.note_shared_tuples(p_project);
    END IF;
    IF expected = 1 THEN
        RETURN (SELECT id FROM public.access_tuples
                WHERE id = ANY(p_tuples)
                  AND public.lodge_access_in_scope(tenant_id, project_id, p_project));
    END IF;
    SELECT coalesce(jsonb_agg(DISTINCT r.value), '[]'::jsonb) INTO requirements
    FROM public.access_tuples t CROSS JOIN LATERAL jsonb_array_elements(t.scope_requirements) r(value)
    WHERE t.id = ANY(p_tuples);
    SELECT ARRAY(
        SELECT DISTINCT m FROM public.access_tuples t CROSS JOIN LATERAL unnest(t.markings) m
        WHERE t.id = ANY(p_tuples) ORDER BY m
    ) INTO markings;
    shared := public.lodge_intern_access_tuple(p_project, requirements, markings);
    -- Reusing another project's row for the same requirement also makes this
    -- project governed by tuples it does not administer.
    IF EXISTS (SELECT 1 FROM public.access_tuples WHERE id = shared AND project_id <> p_project) THEN
        PERFORM lodge_private.note_shared_tuples(p_project);
    END IF;
    RETURN shared;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_intern_access_tuple(
    p_project uuid, p_scopes jsonb, p_markings uuid[]
) RETURNS uuid LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    scopes jsonb;
    markings uuid[];
    tuple_fingerprint text;
    tuple_id uuid;
    project_tenant uuid;
BEGIN
    IF p_scopes IS NULL OR jsonb_typeof(p_scopes) <> 'array' OR p_markings IS NULL
       OR array_position(p_markings, NULL) IS NOT NULL THEN
        RAISE EXCEPTION 'access requirements cannot be null or malformed' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM jsonb_array_elements(p_scopes) requirement
        WHERE jsonb_typeof(requirement) <> 'object'
           OR NOT (requirement ? 'dimension_id' AND requirement ? 'acceptable_keys')
           OR jsonb_typeof(requirement->'dimension_id') <> 'string'
           OR jsonb_typeof(requirement->'acceptable_keys') <> 'array'
           OR (SELECT count(*) FROM jsonb_object_keys(requirement)) <> 2
    ) THEN
        RAISE EXCEPTION 'invalid access scope requirement' USING ERRCODE = '23514';
    END IF;
    SELECT coalesce(jsonb_agg(requirement ORDER BY requirement::text), '[]'::jsonb) INTO scopes
    FROM (
        SELECT DISTINCT jsonb_build_object(
            'dimension_id', value->>'dimension_id',
            'acceptable_keys', (
                SELECT coalesce(jsonb_agg(key ORDER BY key), '[]'::jsonb)
                FROM (SELECT DISTINCT item::uuid AS key
                      FROM jsonb_array_elements_text(value->'acceptable_keys') item) keys
            )
        ) AS requirement
        FROM jsonb_array_elements(p_scopes)
    ) normalized;
    SELECT ARRAY(SELECT DISTINCT m FROM unnest(p_markings) m ORDER BY m) INTO markings;
    IF scopes = '[]'::jsonb AND cardinality(markings) = 0 THEN
        RETURN NULL;
    END IF;
    tuple_fingerprint := encode(sha256(convert_to(
        jsonb_build_object('scopes', scopes, 'markings', markings)::text, 'UTF8'
    )), 'hex');
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    -- A tenant's tuples are one set: the project that first needs a
    -- requirement administers its tuple and every project of the tenant reuses it.
    IF project_tenant IS NOT NULL THEN
        SELECT t.id INTO tuple_id FROM public.access_tuples t
        WHERE t.tenant_id = project_tenant AND t.fingerprint = tuple_fingerprint;
    ELSE
        SELECT t.id INTO tuple_id FROM public.access_tuples t
        WHERE t.tenant_id IS NULL AND t.project_id = p_project AND t.fingerprint = tuple_fingerprint;
    END IF;
    IF tuple_id IS NOT NULL THEN
        PERFORM public.lodge_access_note_tuple_use(p_project, tuple_id);
        RETURN tuple_id;
    END IF;
    LOCK TABLE public.access_tuples IN ROW EXCLUSIVE MODE;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE schemaname = 'public'
          AND tablename = 'entities' AND policyname = 'lodge_record_access'
          AND (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.entities'::regclass)
    ) THEN
        RAISE EXCEPTION 'record enforcement is not active' USING ERRCODE = '42501';
    END IF;
    PERFORM public.lodge_access_lock_scope(coalesce(project_tenant, p_project));
    IF project_tenant IS NOT NULL THEN
        INSERT INTO public.access_tuples(tenant_id, project_id, scope_requirements, markings, fingerprint)
        VALUES (project_tenant, p_project, scopes, markings, tuple_fingerprint)
        ON CONFLICT (tenant_id, fingerprint) DO NOTHING
        RETURNING id INTO tuple_id;
        IF tuple_id IS NULL THEN
            SELECT t.id INTO STRICT tuple_id FROM public.access_tuples t
            WHERE t.tenant_id = project_tenant AND t.fingerprint = tuple_fingerprint;
        END IF;
    ELSE
        INSERT INTO public.access_tuples(tenant_id, project_id, scope_requirements, markings, fingerprint)
        VALUES (NULL, p_project, scopes, markings, tuple_fingerprint)
        ON CONFLICT (project_id, fingerprint) WHERE tenant_id IS NULL DO NOTHING
        RETURNING id INTO tuple_id;
        IF tuple_id IS NULL THEN
            SELECT t.id INTO STRICT tuple_id FROM public.access_tuples t
            WHERE t.tenant_id IS NULL AND t.project_id = p_project
              AND t.fingerprint = tuple_fingerprint;
        END IF;
    END IF;
    PERFORM public.lodge_access_note_tuple_use(p_project, tuple_id);
    RETURN tuple_id;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_access_vocabulary_delete_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    needle text := OLD.id::text;
    scope uuid;
BEGIN
    IF public.lodge_access_vocabulary_rewrite() THEN
        RETURN OLD;
    END IF;
    SELECT coalesce(p.tenant_id, p.id) INTO scope FROM public.projects p WHERE p.id = OLD.project_id;
    IF scope IS NULL THEN
        RETURN OLD;
    END IF;
    PERFORM public.lodge_access_lock_scope(scope);
    IF EXISTS (
        SELECT 1 FROM public.access_rules r
        WHERE public.lodge_access_in_scope(r.tenant_id, r.project_id, OLD.project_id)
          AND position(needle in r.definition::text) > 0
    ) OR EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE public.lodge_access_in_scope(t.tenant_id, t.project_id, OLD.project_id)
          AND (position(needle in t.scope_requirements::text) > 0 OR OLD.id = ANY(t.markings))
    ) OR EXISTS (
        SELECT 1 FROM public.access_principal_grants g
        WHERE public.lodge_access_in_scope(g.tenant_id, g.project_id, OLD.project_id)
          AND (g.key_id = OLD.id OR g.dimension_id = OLD.id)
    ) THEN
        RAISE EXCEPTION 'access vocabulary is still in use' USING ERRCODE = '23503';
    END IF;
    RETURN OLD;
END
$fn$;

-- One refresh per principal and vocabulary scope, however many projects granted.
-- Unifying dimensions rewrites grants wholesale and recomputes visibility itself.
CREATE OR REPLACE FUNCTION public.lodge_access_grants_changed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    principal record;
    query text;
BEGIN
    IF public.lodge_access_vocabulary_rewrite() THEN
        RETURN NULL;
    END IF;
    query := CASE TG_OP
        WHEN 'INSERT' THEN 'SELECT project_id, principal_kind, principal_id FROM new_grants'
        WHEN 'DELETE' THEN 'SELECT project_id, principal_kind, principal_id FROM old_grants'
        ELSE 'SELECT project_id, principal_kind, principal_id FROM new_grants UNION '
             'SELECT project_id, principal_kind, principal_id FROM old_grants'
    END;
    FOR principal IN EXECUTE
        'SELECT DISTINCT ON (coalesce(p.tenant_id, c.project_id), c.principal_kind, c.principal_id) '
        'c.project_id, c.principal_kind, c.principal_id FROM (' || query || ') c '
        'JOIN public.projects p ON p.id = c.project_id '
        'ORDER BY coalesce(p.tenant_id, c.project_id), c.principal_kind, c.principal_id, c.project_id'
    LOOP
        PERFORM public.lodge_refresh_access_visibility(
            principal.project_id, principal.principal_kind, principal.principal_id
        );
    END LOOP;
    RETURN NULL;
END
$fn$;

