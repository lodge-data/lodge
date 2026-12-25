-- @step
CREATE OR REPLACE FUNCTION public.lodge_unify_access_dimensions(
    p_survivor uuid, p_merged uuid[], p_key text, p_name text
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    actor uuid := nullif(current_setting('lodge.principal_id', true), '')::uuid;
    survivor public.access_dimensions%ROWTYPE;
    scope uuid;
    projects uuid[];
    project uuid;
    all_dimensions uuid[] := p_merged || p_survivor;
    dimension_map jsonb;
    key_map jsonb;
    old_keys uuid[];
    old_patterns jsonb[];
    counts jsonb := '{}'::jsonb;
    changed bigint;
    unification uuid := gen_random_uuid();
BEGIN
    IF actor IS NULL OR current_setting('lodge.principal_kind', true) IS DISTINCT FROM 'user' THEN
        RAISE EXCEPTION 'An authenticated person must unify dimensions' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO survivor FROM public.access_dimensions WHERE id = p_survivor FOR UPDATE;
    IF NOT FOUND OR coalesce(cardinality(p_merged), 0) = 0 OR p_survivor = ANY(p_merged) THEN
        RAISE EXCEPTION 'Choose a dimension and the other dimensions to merge into it'
            USING ERRCODE = '22023';
    END IF;
    IF p_key IS NULL OR btrim(p_key) = '' OR p_key ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/'
       OR public.lodge_access_dimension_is_system(p_key) OR btrim(p_name) = '' THEN
        RAISE EXCEPTION 'Choose a name and a tenant key for the combined dimension'
            USING ERRCODE = '22023';
    END IF;
    IF survivor.tenant_id IS NULL THEN
        RAISE EXCEPTION 'Combining dimensions needs an organization' USING ERRCODE = '22023';
    END IF;
    scope := survivor.tenant_id;
    IF public.lodge_access_dimension_is_system(survivor.key) OR EXISTS (
        SELECT 1 FROM unnest(p_merged) m(id) LEFT JOIN public.access_dimensions d ON d.id = m.id
        WHERE d.id IS NULL OR d.kind <> survivor.kind OR d.case_sensitive <> survivor.case_sensitive
           OR NOT public.lodge_access_in_scope(d.tenant_id, d.project_id, survivor.project_id)
           OR public.lodge_access_dimension_is_system(d.key)
    ) THEN
        RAISE EXCEPTION 'These dimensions cannot be combined: they must be ordinary dimensions of '
            'one kind and one case rule in one organization' USING ERRCODE = '22023';
    END IF;
    -- Every project that uses a dimension, or holds authority over it, must agree.
    SELECT array_agg(DISTINCT x.project_id ORDER BY x.project_id) INTO projects FROM (
        SELECT n.project_id FROM public.access_dimension_names n
        WHERE n.dimension_id = ANY(all_dimensions)
        UNION SELECT a.project_id FROM public.access_key_authorities a
        WHERE a.dimension_id = ANY(all_dimensions)
    ) x;
    FOREACH project IN ARRAY projects LOOP
        IF NOT public.lodge_access_admin_write_allowed(project, 'vocabulary.unify', p_survivor::text) THEN
            RAISE EXCEPTION 'Authority over every project involved is required'
                USING ERRCODE = '42501';
        END IF;
    END LOOP;
    FOREACH project IN ARRAY projects LOOP
        PERFORM pg_advisory_xact_lock(hashtextextended(project::text, 1963));
    END LOOP;
    PERFORM public.lodge_access_lock_scope(scope);
    IF EXISTS (SELECT 1 FROM public.access_work w WHERE w.project_id = ANY(projects)
               AND w.status IN ('queued', 'running', 'cancelling')) THEN
        RAISE EXCEPTION 'Access updates are still running in these projects. Try again when they finish.'
            USING ERRCODE = '55006';
    END IF;
    IF EXISTS (SELECT 1 FROM public.access_change_sets c WHERE c.project_id = ANY(projects)
               AND c.status = 'pending') THEN
        RAISE EXCEPTION 'Apply or discard pending access changes in these projects first.'
            USING ERRCODE = '55006';
    END IF;
    IF EXISTS (SELECT 1 FROM public.access_aggregate_rule_versions v
               WHERE v.project_id = ANY(projects) AND EXISTS (
                   SELECT 1 FROM unnest(all_dimensions) d(id)
                   WHERE position(d.id::text in v.definition::text) > 0))
       OR EXISTS (SELECT 1 FROM lodge_private.model_serving_intents i
                  WHERE i.schema_markings && ARRAY(SELECT k.id FROM public.access_keys k
                                                   WHERE k.dimension_id = ANY(all_dimensions))) THEN
        RAISE EXCEPTION 'Aggregate rules or model serving still name these dimensions. '
            'Retire them before combining.' USING ERRCODE = '55006';
    END IF;
    -- One request does bounded work: past this the whole combine rolls back.
    PERFORM set_config('statement_timeout', '20000', true);
    PERFORM lodge_private.begin_access_rewrite();

    -- Keys with the same value become one key. The sealed one survives so a
    -- seal is never lost; otherwise the surviving dimension's key does.
    DROP TABLE IF EXISTS pg_temp.unify_keys;
    CREATE TEMP TABLE unify_keys ON COMMIT DROP AS
    WITH ranked AS (
        SELECT k.id, k.value, k.dimension_id,
               row_number() OVER (PARTITION BY k.value ORDER BY k.sealed DESC,
                   (k.dimension_id = p_survivor) DESC, k.created_at, k.id) AS rank
        FROM public.access_keys k WHERE k.dimension_id = ANY(all_dimensions)
    )
    SELECT r.id AS old_id, c.id AS new_id, r.dimension_id AS old_dimension, r.rank
    FROM ranked r JOIN ranked c ON c.value = r.value AND c.rank = 1;
    SELECT coalesce(jsonb_object_agg(old_id::text, new_id::text), '{}'::jsonb) INTO key_map
    FROM pg_temp.unify_keys WHERE rank > 1;
    SELECT coalesce(jsonb_object_agg(d::text, p_survivor::text), '{}'::jsonb) INTO dimension_map
    FROM unnest(p_merged) d;
    old_keys := ARRAY(SELECT jsonb_object_keys(key_map)::uuid);
    -- What a tuple that still names a replaced dimension or key looks like, in the
    -- form the GIN index on scope requirements answers.
    old_patterns := ARRAY(
        SELECT jsonb_build_array(jsonb_build_object('dimension_id', d::text)) FROM unnest(p_merged) d
    ) || ARRAY(
        SELECT jsonb_build_array(jsonb_build_object('acceptable_keys', jsonb_build_array(k::text)))
        FROM unnest(old_keys) k
    );

    -- Rows administered by a project outside the authorized set would be rewritten
    -- without that project's say, so refuse instead of widening the receipt list.
    IF EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE public.lodge_access_in_scope(t.tenant_id, t.project_id, survivor.project_id)
          AND t.project_id <> ALL (projects)
          AND (t.markings && old_keys OR t.scope_requirements @> ANY (old_patterns))
    ) OR EXISTS (
        SELECT 1 FROM public.access_principal_grants g
        WHERE g.tenant_id = scope AND g.project_id <> ALL (projects)
          AND (g.dimension_id = ANY (p_merged) OR g.key_id = ANY (old_keys))
    ) OR EXISTS (
        SELECT 1 FROM public.access_rules r
        WHERE r.tenant_id = scope AND r.project_id <> ALL (projects)
          AND lodge_private.remap_ids(r.definition, dimension_map || key_map) <> r.definition
    ) THEN
        RAISE EXCEPTION 'A project that is not part of this combine still uses these dimensions. '
            'Include its administrators first.' USING ERRCODE = '55006';
    END IF;

    -- Each project that used a merged dimension also reaches the survivor under a
    -- temporary name, so rows stay valid for the old and the new dimension throughout.
    INSERT INTO public.access_dimension_names(tenant_id, project_id, name, dimension_id)
    SELECT n.tenant_id, n.project_id, '~' || n.name, p_survivor
    FROM public.access_dimension_names n WHERE n.dimension_id = ANY(p_merged)
    ON CONFLICT DO NOTHING;

    -- Make room: a replaced key in the surviving dimension gives up its value.
    UPDATE public.access_keys k SET value = k.value || ':' || k.id::text
    FROM pg_temp.unify_keys u WHERE u.old_id = k.id AND u.rank > 1 AND k.dimension_id = p_survivor;
    UPDATE public.access_keys k SET dimension_id = p_survivor
    FROM pg_temp.unify_keys u WHERE u.old_id = k.id AND u.rank = 1 AND k.dimension_id <> p_survivor;
    GET DIAGNOSTICS changed = ROW_COUNT;
    counts := counts || jsonb_build_object('keys_moved', changed);

    -- Tuples: rewrite requirements that name a merged dimension or key.
    DROP TABLE IF EXISTS pg_temp.unify_tuples;
    CREATE TEMP TABLE unify_tuples ON COMMIT DROP AS
    WITH candidates AS (
        SELECT t.id, t.created_at, t.fingerprint AS old_fingerprint, r.*
        FROM public.access_tuples t
        CROSS JOIN LATERAL lodge_private.remap_requirement(
            t.scope_requirements, t.markings, dimension_map, key_map) r
        WHERE public.lodge_access_in_scope(t.tenant_id, t.project_id, survivor.project_id)
          AND (t.markings && old_keys OR t.scope_requirements @> ANY (old_patterns))
    ), changed_rows AS (
        SELECT c.* FROM candidates c
        JOIN public.access_tuples t ON t.id = c.id
        WHERE c.fingerprint <> t.fingerprint
    ), claimed AS (
        SELECT c.id, c.scopes, c.markings, c.fingerprint,
               row_number() OVER (PARTITION BY c.fingerprint ORDER BY c.created_at, c.id) AS rank,
               EXISTS (SELECT 1 FROM public.access_tuples other
                       WHERE other.tenant_id IS NOT DISTINCT FROM (
                                 SELECT t.tenant_id FROM public.access_tuples t WHERE t.id = c.id)
                         AND other.fingerprint = c.fingerprint AND other.id <> c.id) AS taken
        FROM changed_rows c
    )
    SELECT id, scopes, markings,
           CASE WHEN rank = 1 AND NOT taken THEN fingerprint ELSE fingerprint || ':' || id::text END
               AS fingerprint
    FROM claimed;
    UPDATE public.access_tuples t SET scope_requirements = u.scopes, markings = u.markings,
        fingerprint = u.fingerprint
    FROM pg_temp.unify_tuples u WHERE u.id = t.id;
    GET DIAGNOSTICS changed = ROW_COUNT;
    counts := counts || jsonb_build_object('tuples_rewritten', changed);

    -- Grants: holders of any merged key now hold the surviving key.
    WITH scanned AS (
        SELECT g.id, row_number() OVER (
            PARTITION BY g.project_id, g.principal_kind, g.principal_id,
                coalesce((dimension_map->>g.dimension_id::text)::uuid, g.dimension_id),
                coalesce((key_map->>g.key_id::text)::uuid, g.key_id), g.source_kind, g.source_id
            ORDER BY (g.dimension_id = ANY(p_merged) OR key_map ? g.key_id::text), g.id) AS rank
        FROM public.access_principal_grants g
        WHERE public.lodge_access_in_scope(g.tenant_id, g.project_id, survivor.project_id)
          AND (g.dimension_id = ANY(all_dimensions) OR g.key_id IN (SELECT old_id FROM pg_temp.unify_keys))
    )
    DELETE FROM public.access_principal_grants g USING scanned s WHERE s.id = g.id AND s.rank > 1;
    GET DIAGNOSTICS changed = ROW_COUNT;
    counts := counts || jsonb_build_object('grants_collapsed', changed);
    UPDATE public.access_principal_grants g SET
        dimension_id = coalesce((dimension_map->>g.dimension_id::text)::uuid, g.dimension_id),
        key_id = coalesce((key_map->>g.key_id::text)::uuid, g.key_id)
    WHERE public.lodge_access_in_scope(g.tenant_id, g.project_id, survivor.project_id)
      AND (g.dimension_id = ANY(p_merged) OR key_map ? g.key_id::text);
    GET DIAGNOSTICS changed = ROW_COUNT;
    counts := counts || jsonb_build_object('grants_rewritten', changed);

    -- Authorities keep their project; a holder with two rows in one project keeps their union.
    WITH scanned AS (
        SELECT a.id, row_number() OVER (
            PARTITION BY a.project_id, a.holder_kind, a.holder_id,
                coalesce((dimension_map->>a.dimension_id::text)::uuid, a.dimension_id),
                coalesce((key_map->>a.key_id::text)::uuid, a.key_id)
            ORDER BY (a.dimension_id = ANY(p_merged) OR key_map ? a.key_id::text), a.id) AS rank,
            bool_or(a.may_grant) OVER w AS may_grant, bool_or(a.may_assign) OVER w AS may_assign,
            bool_or(a.may_remove) OVER w AS may_remove
        FROM public.access_key_authorities a
        WHERE a.dimension_id = ANY(all_dimensions)
        WINDOW w AS (PARTITION BY a.project_id, a.holder_kind, a.holder_id,
                coalesce((dimension_map->>a.dimension_id::text)::uuid, a.dimension_id),
                coalesce((key_map->>a.key_id::text)::uuid, a.key_id))
    ), kept AS (
        UPDATE public.access_key_authorities a SET may_grant = s.may_grant,
            may_assign = s.may_assign, may_remove = s.may_remove
        FROM scanned s WHERE s.id = a.id AND s.rank = 1 RETURNING a.id
    )
    DELETE FROM public.access_key_authorities a USING scanned s WHERE s.id = a.id AND s.rank > 1;
    UPDATE public.access_key_authorities a SET
        dimension_id = coalesce((dimension_map->>a.dimension_id::text)::uuid, a.dimension_id),
        key_id = coalesce((key_map->>a.key_id::text)::uuid, a.key_id)
    WHERE a.dimension_id = ANY(p_merged) OR key_map ? a.key_id::text;

    -- Rules and the input approvals that describe them.
    UPDATE public.access_rules r SET definition = lodge_private.remap_ids(
        r.definition, dimension_map || key_map)
    WHERE public.lodge_access_in_scope(r.tenant_id, r.project_id, survivor.project_id)
      AND lodge_private.remap_ids(r.definition, dimension_map || key_map) <> r.definition;
    GET DIAGNOSTICS changed = ROW_COUNT;
    counts := counts || jsonb_build_object('rules_rewritten', changed);
    UPDATE lodge_private.access_input_policies p SET
        needs = lodge_private.remap_ids(p.needs, dimension_map || key_map),
        definition_digest = encode(public.digest(r.definition::text, 'sha256'), 'hex')
    FROM public.access_rules r
    WHERE r.id = p.rule_id AND r.project_id = ANY(projects)
      AND p.definition_digest <> encode(public.digest(r.definition::text, 'sha256'), 'hex');

    -- Folders carry their own requirement.
    UPDATE public.asset_folders f SET
        scope_requirements = x.scopes, markings = x.markings
    FROM public.asset_folders src
    CROSS JOIN LATERAL lodge_private.remap_requirement(
        src.scope_requirements, src.markings, dimension_map, key_map) x
    WHERE f.id = src.id AND f.project_id = ANY(projects)
      AND (x.scopes <> src.scope_requirements OR x.markings <> src.markings);

    -- Every other reference is a foreign key; follow them all.
    PERFORM lodge_private.unify_follow_references(dimension_map, key_map);

    -- Nothing that is not history may still name what is about to go.
    IF EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE (t.tenant_id = scope OR (t.tenant_id IS NULL AND t.project_id = scope))
          AND (t.markings && old_keys OR t.scope_requirements @> ANY (old_patterns))
    ) OR EXISTS (
        SELECT 1 FROM public.access_rules r
        WHERE public.lodge_access_in_scope(r.tenant_id, r.project_id, survivor.project_id)
          AND lodge_private.remap_ids(r.definition, dimension_map || key_map) <> r.definition
    ) OR EXISTS (
        SELECT 1 FROM public.access_principal_grants g
        WHERE g.dimension_id = ANY(p_merged) OR key_map ? g.key_id::text
    ) THEN
        RAISE EXCEPTION 'Combining dimensions left a reference behind' USING ERRCODE = '55006';
    END IF;
    DELETE FROM public.access_dimension_names WHERE name LIKE '~%' AND dimension_id = p_survivor;
    UPDATE public.access_dimension_names SET dimension_id = p_survivor
    WHERE dimension_id = ANY(p_merged);
    DELETE FROM public.access_keys k USING pg_temp.unify_keys u WHERE u.old_id = k.id AND u.rank > 1;
    GET DIAGNOSTICS changed = ROW_COUNT;
    counts := counts || jsonb_build_object('keys_merged', changed);
    DELETE FROM public.access_dimensions WHERE id = ANY(p_merged);
    UPDATE public.access_dimensions SET key = p_key, name = btrim(p_name), qualified = false,
        updated_at = now() WHERE id = p_survivor;

    -- Principals now see what either vocabulary showed them.
    DROP TABLE IF EXISTS pg_temp.unify_affected;
    CREATE TEMP TABLE unify_affected ON COMMIT DROP AS
    SELECT t.id, t.tenant_id, t.project_id, t.scope_requirements, t.markings,
           md5(t.scope_requirements::text || t.markings::text) AS content,
           ARRAY(SELECT item::uuid FROM jsonb_array_elements(t.scope_requirements) c(r),
                 jsonb_array_elements_text(r->'acceptable_keys') item) || t.markings AS keys,
           ARRAY(SELECT (r->>'dimension_id')::uuid FROM jsonb_array_elements(t.scope_requirements) c(r))
               AS dimensions
    FROM public.access_tuples t
    WHERE public.lodge_access_in_scope(t.tenant_id, t.project_id, survivor.project_id)
      AND (t.markings && ARRAY(SELECT k.id FROM public.access_keys k WHERE k.dimension_id = p_survivor)
           OR EXISTS (SELECT 1 FROM jsonb_array_elements(t.scope_requirements) c(r)
                      WHERE (r->>'dimension_id')::uuid = p_survivor));
    DELETE FROM public.principal_visible_tuples v USING pg_temp.unify_affected a WHERE v.tuple_id = a.id;
    -- Whether a person may see a tuple depends only on what it requires, and after
    -- the merge many projects' tuples require the same thing: decide each distinct
    -- requirement once, then give every tuple that has it the same people.
    DROP TABLE IF EXISTS pg_temp.unify_allowed;
    CREATE TEMP TABLE unify_allowed ON COMMIT DROP AS
    SELECT a.content, c.principal_kind, c.principal_id
    FROM (SELECT DISTINCT ON (content) * FROM pg_temp.unify_affected ORDER BY content, id) a
    CROSS JOIN LATERAL (
        SELECT DISTINCT g.principal_kind, g.principal_id FROM public.access_principal_grants g
        WHERE g.tenant_id = scope
          AND (g.key_id = ANY(a.keys) OR g.dimension_id = ANY(a.dimensions))
    ) c
    WHERE lodge_private.tuple_allows_in_scope(
        scope, a.scope_requirements, a.markings, c.principal_kind, c.principal_id);
    INSERT INTO public.principal_visible_tuples
        (tenant_id, project_id, principal_kind, principal_id, tuple_id)
    SELECT a.tenant_id, a.project_id, l.principal_kind, l.principal_id, a.id
    FROM pg_temp.unify_affected a JOIN pg_temp.unify_allowed l ON l.content = a.content;
    GET DIAGNOSTICS changed = ROW_COUNT;
    counts := counts || jsonb_build_object('visibility_rows', changed);

    INSERT INTO lodge_private.network_analysis_changes(project_id)
    SELECT unnest(projects);
    PERFORM lodge_private.end_access_rewrite();
    INSERT INTO lodge_private.access_vocabulary_unifications
        (id, tenant_id, survivor_id, merged_ids, tenant_key, project_ids, actor_id, counts)
    VALUES (unification, survivor.tenant_id, p_survivor, p_merged, p_key, projects, actor, counts);
    RETURN jsonb_build_object('id', unification, 'dimension_id', p_survivor, 'key', p_key,
        'project_ids', to_jsonb(projects), 'counts', counts);
END
$fn$;

