-- Lodge manages some access dimensions itself: the classification hold
-- (lodge_system), the Former members folder (library_former_members), and one
-- dimension per shared item (sharing_*, sharing_edit_*). They are not
-- restriction categories people choose, so the Library's restrict picker and
-- the administrator's dimension list leave them out, and a folder keeps
-- exactly the system restrictions it already has.
CREATE FUNCTION public.lodge_access_dimension_is_system(p_key text) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog AS $fn$
    SELECT p_key = 'lodge_system' OR p_key = 'library_former_members' OR p_key LIKE 'sharing\_%'
$fn$;

-- The system restrictions in a folder setting, normalized so a stored setting
-- and a requested one compare equal when they say the same thing.
CREATE FUNCTION lodge_private.system_folder_restrictions(
    p_project uuid, p_scopes jsonb, p_markings uuid[]
) RETURNS jsonb LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT jsonb_build_object(
        'scopes', coalesce((
            SELECT jsonb_agg(jsonb_build_object(
                'dimension_id', c->>'dimension_id',
                'acceptable_keys', (
                    SELECT jsonb_agg(DISTINCT k ORDER BY k)
                    FROM jsonb_array_elements_text(c->'acceptable_keys') k
                )
            ) ORDER BY c->>'dimension_id')
            FROM jsonb_array_elements(coalesce(p_scopes, '[]'::jsonb)) c
            JOIN public.access_dimensions d ON d.id = (c->>'dimension_id')::uuid
            WHERE d.project_id = p_project AND public.lodge_access_dimension_is_system(d.key)
        ), '[]'::jsonb),
        'markings', coalesce((
            SELECT jsonb_agg(DISTINCT m.id ORDER BY m.id)
            FROM unnest(coalesce(p_markings, '{}')) m(id)
            JOIN public.access_keys k ON k.id = m.id
            JOIN public.access_dimensions d ON d.id = k.dimension_id
            WHERE d.project_id = p_project AND public.lodge_access_dimension_is_system(d.key)
        ), '[]'::jsonb)
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_private.system_folder_restrictions(uuid, jsonb, uuid[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.lodge_library_access_vocabulary(p_project uuid) RETURNS jsonb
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
          AND NOT public.lodge_access_dimension_is_system(d.key)
    ), '[]'::jsonb);
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_library_set_folder_access(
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
    IF lodge_private.system_folder_restrictions(p_project, p_scopes, p_markings)
       IS DISTINCT FROM (
           SELECT lodge_private.system_folder_restrictions(p_project, f.scope_requirements, f.markings)
           FROM public.asset_folders f WHERE f.id = p_folder AND f.project_id = p_project
       ) THEN
        RAISE EXCEPTION 'Lodge manages some of this folder''s restrictions. They cannot be added, changed or removed here.'
            USING ERRCODE = '22023';
    END IF;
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
