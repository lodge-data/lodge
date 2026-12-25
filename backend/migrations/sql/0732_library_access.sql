-- ----------------------------------------------------------- folder access

CREATE FUNCTION public.lodge_library_set_folder_access(
    p_project uuid, p_folder uuid, p_scopes jsonb, p_markings uuid[],
    p_dry_run boolean DEFAULT false
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    clause jsonb;
    changes jsonb := '[]'::jsonb;
    changed record;
    counts jsonb;
    subtree uuid[];
    seen text[] := '{}';
    result jsonb;
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.folder.access', jsonb_build_array(p_project, p_folder, p_scopes, p_markings, p_dry_run)
    );
    IF p_scopes IS NULL OR jsonb_typeof(p_scopes) <> 'array' OR p_markings IS NULL
       OR array_position(p_markings, NULL) IS NOT NULL THEN
        RAISE EXCEPTION 'invalid folder access' USING ERRCODE = '22023';
    END IF;
    FOR clause IN SELECT value FROM jsonb_array_elements(p_scopes) LOOP
        IF jsonb_typeof(clause) <> 'object' OR NOT (clause ? 'dimension_id' AND clause ? 'acceptable_keys')
           OR jsonb_typeof(clause->'acceptable_keys') <> 'array'
           OR jsonb_array_length(clause->'acceptable_keys') = 0
           OR (SELECT count(*) FROM jsonb_object_keys(clause)) <> 2 THEN
            RAISE EXCEPTION 'invalid scope requirement' USING ERRCODE = '22023';
        END IF;
        IF (clause->>'dimension_id') = ANY (seen) THEN
            RAISE EXCEPTION 'a folder names each dimension once' USING ERRCODE = '22023';
        END IF;
        seen := seen || (clause->>'dimension_id');
        IF NOT EXISTS (
            SELECT 1 FROM public.access_dimensions d
            WHERE d.id = (clause->>'dimension_id')::uuid AND d.project_id = p_project
              AND d.kind = 'scope'
        ) OR EXISTS (
            SELECT 1 FROM jsonb_array_elements_text(clause->'acceptable_keys') k
            WHERE NOT EXISTS (
                SELECT 1 FROM public.access_keys ak
                WHERE ak.id = k::uuid AND ak.dimension_id = (clause->>'dimension_id')::uuid
            )
        ) THEN
            RAISE EXCEPTION 'scope requirement does not match the project dimensions'
                USING ERRCODE = '22023';
        END IF;
    END LOOP;
    IF EXISTS (
        SELECT 1 FROM unnest(p_markings) m
        WHERE NOT EXISTS (
            SELECT 1 FROM public.access_keys k JOIN public.access_dimensions d
                ON d.id = k.dimension_id
            WHERE k.id = m AND d.project_id = p_project AND d.kind = 'marking'
        )
    ) THEN
        RAISE EXCEPTION 'unknown marking' USING ERRCODE = '22023';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT coalesce(array_agg(s), '{}') INTO subtree FROM lodge_private.folder_subtree(p_folder) s;
    PERFORM lodge_private.lock_folders(subtree);
    counts := lodge_private.folder_item_counts(subtree);
    BEGIN
        UPDATE public.asset_folders
        SET scope_requirements = (
                SELECT coalesce(jsonb_agg(jsonb_build_object(
                    'dimension_id', c->>'dimension_id',
                    'acceptable_keys', (
                        SELECT jsonb_agg(DISTINCT k ORDER BY k)
                        FROM jsonb_array_elements_text(c->'acceptable_keys') k
                    )
                ) ORDER BY c->>'dimension_id'), '[]'::jsonb)
                FROM jsonb_array_elements(p_scopes) c
            ),
            markings = ARRAY(SELECT DISTINCT m FROM unnest(p_markings) m ORDER BY m),
            updated_at = now()
        WHERE id = p_folder AND project_id = p_project AND trashed_at IS NULL;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'folder not found' USING ERRCODE = '42704';
        END IF;
        FOR changed IN SELECT * FROM lodge_private.recompute_subtree(p_project, p_folder) LOOP
            changes := changes || jsonb_build_object(
                'old_tuple', changed.old_tuple, 'new_tuple', changed.new_tuple,
                'items', coalesce((counts->>changed.folder_id::text)::bigint, 0)
            );
        END LOOP;
        result := jsonb_build_object('transitions', lodge_private.transition_summary(changes));
        IF p_dry_run THEN
            RAISE EXCEPTION 'dry run' USING ERRCODE = 'LD001';
        END IF;
    EXCEPTION WHEN SQLSTATE 'LD001' THEN
        RETURN result;
    END;
    RETURN result;
END
$fn$;

-- Names of the dimensions and keys an item's requirement mentions. The tables
-- are private to governance, so display names come through this function.
CREATE FUNCTION public.lodge_library_access_names(p_project uuid, p_ids uuid[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.access.names', jsonb_build_array(p_project, p_ids)
    );
    RETURN coalesce((
        SELECT jsonb_object_agg(id::text, entry)
        FROM (
            SELECT k.id, jsonb_build_object(
                'type', 'key', 'name', k.name, 'dimension_id', d.id,
                'dimension_name', d.name, 'dimension_kind', d.kind) AS entry
            FROM public.access_keys k JOIN public.access_dimensions d ON d.id = k.dimension_id
            WHERE k.project_id = p_project AND k.id = ANY (p_ids)
            UNION ALL
            SELECT d.id, jsonb_build_object('type', 'dimension', 'name', d.name,
                'dimension_id', d.id, 'dimension_name', d.name, 'dimension_kind', d.kind)
            FROM public.access_dimensions d
            WHERE d.project_id = p_project AND d.id = ANY (p_ids)
        ) named
    ), '{}'::jsonb);
END
$fn$;

-- Every dimension of the project with its keys, to choose from when a folder
-- is given a requirement.
CREATE FUNCTION public.lodge_library_access_vocabulary(p_project uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.access.vocabulary', jsonb_build_array(p_project)
    );
    RETURN coalesce((
        SELECT jsonb_agg(jsonb_build_object(
            'id', d.id, 'kind', d.kind, 'key', d.key, 'name', d.name,
            'keys', coalesce((
                SELECT jsonb_agg(jsonb_build_object('id', k.id, 'value', k.value, 'name', k.name)
                                 ORDER BY k.name)
                FROM public.access_keys k WHERE k.dimension_id = d.id), '[]'::jsonb)
        ) ORDER BY d.kind, d.name)
        FROM public.access_dimensions d WHERE d.project_id = p_project
    ), '[]'::jsonb);
END
$fn$;

-- What requires access to an item, where each part comes from, and optionally
-- whether one principal holds it. The caller has already been shown the item.
CREATE FUNCTION public.lodge_library_item_access(
    p_project uuid, p_kind text, p_id uuid,
    p_principal_kind text DEFAULT NULL, p_principal_id text DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    effective uuid;
    scopes jsonb := '[]'::jsonb;
    markings uuid[] := '{}';
    sources jsonb := '[]'::jsonb;
    verdict jsonb := NULL;
    missing_scopes jsonb;
    missing_markings uuid[];
    holder uuid;
    chain jsonb := '[]'::jsonb;
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.item.access', jsonb_build_array(p_project, p_kind, p_id, p_principal_kind, p_principal_id)
    );
    IF p_kind = 'folder' THEN
        holder := p_id;
        SELECT access_tuple_id INTO effective FROM public.asset_folders
        WHERE id = p_id AND project_id = p_project;
    ELSIF lodge_private.library_asset_table(p_kind) IS NULL THEN
        RAISE EXCEPTION 'unsupported item' USING ERRCODE = '22023';
    ELSE
        EXECUTE format(
            'SELECT access_tuple_id FROM public.%I WHERE id = $1 AND project_id = $2',
            lodge_private.library_asset_table(p_kind)
        ) INTO effective USING p_id, p_project;
        SELECT folder_id INTO holder FROM public.asset_folder_placements
        WHERE project_id = p_project AND asset_kind = p_kind
          AND logical_asset_id = lodge_private.placement_logical_id(p_project, p_kind, p_id);
        SELECT coalesce(jsonb_agg(jsonb_build_object(
            'source_kind', c.source_kind, 'source_id', c.source_id,
            'scopes', t.scope_requirements, 'markings', to_jsonb(t.markings)
        ) ORDER BY c.source_kind, c.created_at), '[]'::jsonb)
        INTO sources
        FROM public.access_requirement_contributions c
        JOIN public.access_tuples t ON t.id = c.tuple_id
        WHERE c.project_id = p_project AND c.target_kind = p_kind AND c.property_name IS NULL
          AND c.target_id = lodge_private.placement_logical_id(p_project, p_kind, p_id);
    END IF;
    IF effective IS NOT NULL THEN
        SELECT t.scope_requirements, t.markings INTO scopes, markings
        FROM public.access_tuples t WHERE t.id = effective;
    END IF;
    IF holder IS NOT NULL THEN
        -- The folders on the way to the root that set a requirement, nearest first.
        WITH RECURSIVE up(id, parent_id, depth, name, scope_requirements, markings) AS (
            SELECT f.id, f.parent_id, 0, f.name, f.scope_requirements, f.markings
            FROM public.asset_folders f WHERE f.id = holder AND f.project_id = p_project
            UNION ALL
            SELECT f.id, f.parent_id, u.depth + 1, f.name, f.scope_requirements, f.markings
            FROM up u JOIN public.asset_folders f ON f.id = u.parent_id
        )
        -- Qualified: the function's own ``markings`` variable shares the name.
        SELECT coalesce(jsonb_agg(jsonb_build_object(
            'folder_id', u.id, 'name', u.name, 'depth', u.depth,
            'scopes', u.scope_requirements, 'markings', to_jsonb(u.markings)
        ) ORDER BY u.depth), '[]'::jsonb) INTO chain
        FROM up u
        WHERE jsonb_array_length(u.scope_requirements) > 0 OR cardinality(u.markings) > 0;
    END IF;
    IF p_principal_id IS NOT NULL THEN
        SELECT coalesce(jsonb_agg(r.value), '[]'::jsonb) INTO missing_scopes
        FROM jsonb_array_elements(scopes) r(value)
        WHERE NOT EXISTS (
            SELECT 1 FROM public.access_principal_grants g
            WHERE g.project_id = p_project AND g.principal_kind = p_principal_kind
              AND g.principal_id = p_principal_id
              AND (g.dimension_id = (r.value->>'dimension_id')::uuid
                   OR g.key_id IN (SELECT value::uuid
                                   FROM jsonb_array_elements_text(r.value->'acceptable_keys')))
        );
        SELECT coalesce(array_agg(m.id), '{}') INTO missing_markings
        FROM unnest(markings) m(id)
        WHERE NOT EXISTS (
            SELECT 1 FROM public.access_principal_grants g
            WHERE g.project_id = p_project AND g.principal_kind = p_principal_kind
              AND g.principal_id = p_principal_id AND g.key_id = m.id
        );
        verdict := jsonb_build_object(
            'allowed', jsonb_array_length(missing_scopes) = 0
                AND cardinality(missing_markings) = 0,
            'missing_scopes', missing_scopes,
            'missing_markings', to_jsonb(missing_markings)
        );
    END IF;
    RETURN jsonb_build_object(
        'scopes', scopes, 'markings', to_jsonb(markings), 'sources', sources,
        'folders', chain, 'check', verdict
    );
END
$fn$;
