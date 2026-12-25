-- Library operations. Each function is SECURITY DEFINER and executable by the
-- runtime role: it validates tenant, project and structure itself, and the API
-- routes check the caller's visibility of every named item and capability first.
-- Dry runs execute the real work in a sub-transaction that is rolled back, so a
-- preview is computed by exactly the code that applies the change.

CREATE FUNCTION lodge_private.lock_folders(p_folders uuid[]) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT pg_advisory_xact_lock(hashtextextended(f::text, 1965))
    FROM (SELECT DISTINCT f FROM unnest(p_folders) f ORDER BY f) ordered
$fn$;

CREATE FUNCTION lodge_private.folder_subtree(p_root uuid) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    WITH RECURSIVE tree(id) AS (
        SELECT p_root
        UNION ALL
        SELECT f.id FROM tree t JOIN public.asset_folders f ON f.parent_id = t.id
    ) SELECT id FROM tree
$fn$;

-- Give every placement in one folder the requirement the folder now carries.
CREATE FUNCTION lodge_private.sync_folder_placements(p_project uuid, p_folder uuid)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    wanted uuid;
    item record;
    touched integer := 0;
BEGIN
    SELECT own_access_tuple_id INTO wanted FROM public.asset_folders WHERE id = p_folder;
    FOR item IN
        SELECT p.asset_kind, p.logical_asset_id
        FROM public.asset_folder_placements p
        LEFT JOIN public.access_requirement_contributions c
            ON c.project_id = p.project_id AND c.target_kind = p.asset_kind
           AND c.target_id = p.logical_asset_id AND c.source_kind = 'folder'
           AND c.property_name IS NULL
        WHERE p.folder_id = p_folder AND p.project_id = p_project AND p.purged_at IS NULL
          AND (
              (wanted IS NULL AND c.id IS NOT NULL)
              OR (wanted IS NOT NULL AND (
                  c.id IS NULL OR c.tuple_id <> wanted OR c.source_id <> p_folder
              ))
          )
        ORDER BY p.asset_kind, p.logical_asset_id
    LOOP
        PERFORM lodge_private.apply_folder_contribution(
            p_project, item.asset_kind, item.logical_asset_id, p_folder, wanted
        );
        touched := touched + 1;
    END LOOP;
    RETURN touched;
END
$fn$;

-- Recompute the effective requirement of a folder and everything below it, and
-- push changed requirements to the assets placed directly in each folder.
-- Returns one row per changed folder: the folder, its old and new tuple.
CREATE FUNCTION lodge_private.recompute_subtree(p_project uuid, p_root uuid)
RETURNS TABLE (folder_id uuid, old_tuple uuid, new_tuple uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    item record;
    wanted uuid;
BEGIN
    FOR item IN
        SELECT f.id, f.own_access_tuple_id, f.parent_id
        FROM public.asset_folders f
        WHERE f.id IN (SELECT lodge_private.folder_subtree(p_root))
        ORDER BY f.id
    LOOP
        wanted := lodge_private.folder_tuple(p_project, item.id);
        IF wanted IS DISTINCT FROM item.own_access_tuple_id THEN
            UPDATE public.asset_folders
            SET own_access_tuple_id = wanted, updated_at = now()
            WHERE id = item.id;
            PERFORM lodge_private.sync_folder_placements(p_project, item.id);
            UPDATE public.asset_shortcuts SET access_tuple_id = wanted
            WHERE project_id = p_project AND target_kind = 'folder' AND target_id = item.id;
            PERFORM lodge_private.mark_folder_dirty(p_project, item.parent_id);
            folder_id := item.id;
            old_tuple := item.own_access_tuple_id;
            new_tuple := wanted;
            RETURN NEXT;
        END IF;
    END LOOP;
    PERFORM lodge_private.mark_folder_dirty(p_project, p_root);
END
$fn$;

-- Fold folder-level transitions and placement counts into a result document:
-- how many items go from one requirement to another, with both definitions.
CREATE FUNCTION lodge_private.transition_summary(p_changes jsonb) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'from_tuple', t.old_tuple, 'to_tuple', t.new_tuple, 'count', t.items,
        'from_scopes', coalesce(a.scope_requirements, '[]'::jsonb),
        'from_markings', coalesce(to_jsonb(a.markings), '[]'::jsonb),
        'to_scopes', coalesce(b.scope_requirements, '[]'::jsonb),
        'to_markings', coalesce(to_jsonb(b.markings), '[]'::jsonb)
    ) ORDER BY t.items DESC), '[]'::jsonb)
    FROM (
        SELECT NULLIF(c->>'old_tuple', '')::uuid AS old_tuple,
               NULLIF(c->>'new_tuple', '')::uuid AS new_tuple,
               sum((c->>'items')::bigint) AS items
        FROM jsonb_array_elements(p_changes) c
        WHERE NULLIF(c->>'old_tuple', '') IS DISTINCT FROM NULLIF(c->>'new_tuple', '')
          AND (c->>'items')::bigint > 0
        GROUP BY 1, 2
    ) t
    LEFT JOIN public.access_tuples a ON a.id = t.old_tuple
    LEFT JOIN public.access_tuples b ON b.id = t.new_tuple
$fn$;

CREATE FUNCTION lodge_private.folder_item_counts(p_folders uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(jsonb_object_agg(folder_id::text, items), '{}'::jsonb)
    FROM (
        SELECT p.folder_id, count(*) AS items FROM public.asset_folder_placements p
        WHERE p.folder_id = ANY (p_folders) AND p.purged_at IS NULL GROUP BY p.folder_id
    ) counts
$fn$;

-- ---------------------------------------------------------------- folders

CREATE FUNCTION public.lodge_library_root(p_project uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.root', jsonb_build_array(p_project)
    );
    RETURN lodge_private.project_root_folder(p_project);
END
$fn$;

CREATE FUNCTION lodge_private.new_folder(p_project uuid, p_parent uuid, p_name text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    parent public.asset_folders%ROWTYPE;
    created_id uuid := gen_random_uuid();
    own_tuple uuid;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(p_project::text, 1963));
    SELECT * INTO parent FROM public.asset_folders WHERE id = p_parent;
    IF NOT FOUND OR parent.project_id <> p_project OR parent.trashed_at IS NOT NULL THEN
        RAISE EXCEPTION 'folder not found' USING ERRCODE = '42704';
    END IF;
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(p_parent::text, 1965));
    INSERT INTO public.asset_folders (id, tenant_id, project_id, parent_id, name, created_by)
    VALUES (created_id, parent.tenant_id, p_project, p_parent, btrim(p_name),
            lodge_private.library_actor());
    own_tuple := lodge_private.folder_tuple(p_project, created_id);
    IF own_tuple IS NOT NULL THEN
        UPDATE public.asset_folders SET own_access_tuple_id = own_tuple WHERE id = created_id;
    END IF;
    PERFORM lodge_private.add_folder_content(p_project, p_parent, own_tuple);
    RETURN created_id;
END
$fn$;

CREATE FUNCTION public.lodge_library_create_folder(p_project uuid, p_parent uuid, p_name text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.folder.create', jsonb_build_array(p_project, p_parent, p_name)
    );
    RETURN lodge_private.new_folder(
        p_project, coalesce(p_parent, lodge_private.project_root_folder(p_project)), p_name
    );
END
$fn$;

CREATE FUNCTION public.lodge_library_rename_folder(p_project uuid, p_folder uuid, p_name text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.folder.rename', jsonb_build_array(p_project, p_folder, p_name)
    );
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    UPDATE public.asset_folders SET name = btrim(p_name), updated_at = now()
    WHERE id = p_folder AND project_id = p_project AND parent_id IS NOT NULL
      AND trashed_at IS NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'folder not found' USING ERRCODE = '42704';
    END IF;
END
$fn$;

-- Create the folders of a dropped or picked directory tree under p_parent.
-- p_paths lists directories as slash-separated paths relative to the drop; the
-- result maps each path to its new folder. Every call makes new folders.
CREATE FUNCTION public.lodge_library_ensure_paths(p_project uuid, p_parent uuid, p_paths text[])
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    root_id uuid := coalesce(p_parent, lodge_private.project_root_folder(p_project));
    mapping jsonb := '{}'::jsonb;
    one_path text;
    segments text[];
    prefix text;
    parent_of uuid;
    depth integer;
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.paths.create', jsonb_build_array(p_project, p_parent, p_paths)
    );
    IF coalesce(cardinality(p_paths), 0) > 20000 THEN
        RAISE EXCEPTION 'too many folders in one upload' USING ERRCODE = '54000';
    END IF;
    FOR one_path IN SELECT DISTINCT p FROM unnest(p_paths) p ORDER BY p LOOP
        segments := string_to_array(btrim(one_path, '/'), '/');
        IF array_length(segments, 1) IS NULL OR array_length(segments, 1) > 64 THEN
            RAISE EXCEPTION 'invalid folder path' USING ERRCODE = '22023';
        END IF;
        prefix := NULL;
        parent_of := root_id;
        FOR depth IN 1 .. array_length(segments, 1) LOOP
            prefix := CASE WHEN prefix IS NULL THEN segments[depth] ELSE prefix || '/' || segments[depth] END;
            IF mapping ? prefix THEN
                parent_of := (mapping->>prefix)::uuid;
            ELSE
                parent_of := lodge_private.new_folder(p_project, parent_of, segments[depth]);
                mapping := mapping || jsonb_build_object(prefix, parent_of);
            END IF;
        END LOOP;
    END LOOP;
    RETURN mapping;
END
$fn$;

-- -------------------------------------------------------------- shortcuts

CREATE FUNCTION public.lodge_library_create_shortcut(
    p_project uuid, p_folder uuid, p_kind text, p_target uuid, p_name text DEFAULT NULL
) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    holder public.asset_folders%ROWTYPE;
    mirror uuid;
    target_id uuid := p_target;
    created_id uuid;
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.shortcut.create', jsonb_build_array(p_project, p_folder, p_kind, p_target, p_name)
    );
    SELECT * INTO holder FROM public.asset_folders
    WHERE id = p_folder AND project_id = p_project AND trashed_at IS NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'folder not found' USING ERRCODE = '42704';
    END IF;
    IF p_kind = 'folder' THEN
        SELECT access_tuple_id INTO mirror FROM public.asset_folders
        WHERE id = p_target AND project_id = p_project AND parent_id IS NOT NULL
          AND trashed_at IS NULL;
    ELSE
        target_id := lodge_private.placement_logical_id(p_project, p_kind, p_target);
        SELECT access_tuple_id INTO mirror FROM public.asset_folder_placements
        WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = target_id
          AND trashed_at IS NULL AND purged_at IS NULL;
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'shortcut target not found' USING ERRCODE = '42704';
    END IF;
    INSERT INTO public.asset_shortcuts
        (tenant_id, project_id, folder_id, target_kind, target_id, name_override,
         access_tuple_id, created_by)
    VALUES (holder.tenant_id, p_project, p_folder, p_kind, target_id, NULLIF(btrim(p_name), ''),
            mirror, lodge_private.library_actor())
    RETURNING id INTO created_id;
    RETURN created_id;
END
$fn$;

CREATE FUNCTION public.lodge_library_rename_shortcut(p_project uuid, p_shortcut uuid, p_name text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.shortcut.rename', jsonb_build_array(p_project, p_shortcut, p_name)
    );
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    UPDATE public.asset_shortcuts SET name_override = NULLIF(btrim(p_name), ''), updated_at = now()
    WHERE id = p_shortcut AND project_id = p_project AND trashed_at IS NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'shortcut not found' USING ERRCODE = '42704';
    END IF;
END
$fn$;

-- ------------------------------------------------------------------- move

-- p_items: [{"type": "folder" | <asset kind> | "shortcut", "id": uuid}].
CREATE FUNCTION public.lodge_library_move(
    p_project uuid, p_items jsonb, p_destination uuid, p_dry_run boolean DEFAULT false
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    destination public.asset_folders%ROWTYPE;
    item record;
    placement public.asset_folder_placements%ROWTYPE;
    moved jsonb := '[]'::jsonb;
    changes jsonb := '[]'::jsonb;
    changed record;
    subtree uuid[];
    counts jsonb;
    dest_tuple uuid;
    old_parent uuid;
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.move', jsonb_build_array(p_project, p_items, p_destination, p_dry_run)
    );
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' OR jsonb_array_length(p_items) = 0 THEN
        RAISE EXCEPTION 'nothing to move' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO destination FROM public.asset_folders WHERE id = p_destination;
    IF NOT FOUND OR destination.project_id <> p_project OR destination.trashed_at IS NOT NULL THEN
        RAISE EXCEPTION 'destination folder not found' USING ERRCODE = '42704';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT coalesce(array_agg(s), '{}') INTO subtree
    FROM jsonb_to_recordset(p_items) AS i(type text, id uuid)
    CROSS JOIN LATERAL lodge_private.folder_subtree(i.id) s WHERE i.type = 'folder';
    PERFORM lodge_private.lock_folders(subtree || p_destination);
    counts := lodge_private.folder_item_counts(subtree);
    BEGIN
        FOR item IN
            SELECT i.type, i.id FROM jsonb_to_recordset(p_items) AS i(type text, id uuid)
            ORDER BY (i.type = 'folder') DESC, i.type, i.id
        LOOP
            IF item.type = 'folder' THEN
                SELECT parent_id INTO old_parent FROM public.asset_folders
                WHERE id = item.id AND project_id = p_project AND parent_id IS NOT NULL
                  AND trashed_at IS NULL;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'folder not found' USING ERRCODE = '42704';
                END IF;
                IF item.id = p_destination OR p_destination IN (
                    SELECT lodge_private.folder_subtree(item.id)
                ) THEN
                    RAISE EXCEPTION 'a folder cannot move into itself' USING ERRCODE = '23514';
                END IF;
                IF old_parent <> p_destination THEN
                    UPDATE public.asset_folders SET parent_id = p_destination, updated_at = now()
                    WHERE id = item.id;
                    PERFORM lodge_private.mark_folder_dirty(p_project, old_parent);
                    PERFORM lodge_private.add_folder_content(
                        p_project, p_destination,
                        (SELECT access_tuple_id FROM public.asset_folders WHERE id = item.id)
                    );
                END IF;
                moved := moved || jsonb_build_object(
                    'type', 'folder', 'id', item.id, 'from_folder_id', old_parent
                );
            ELSIF item.type = 'shortcut' THEN
                UPDATE public.asset_shortcuts s SET folder_id = p_destination, updated_at = now()
                FROM public.asset_shortcuts old
                WHERE s.id = item.id AND old.id = s.id AND s.project_id = p_project
                  AND s.trashed_at IS NULL
                RETURNING old.folder_id INTO old_parent;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'shortcut not found' USING ERRCODE = '42704';
                END IF;
                moved := moved || jsonb_build_object(
                    'type', 'shortcut', 'id', item.id, 'from_folder_id', old_parent
                );
            ELSE
                SELECT * INTO placement FROM public.asset_folder_placements p
                WHERE p.project_id = p_project AND p.asset_kind = item.type
                  AND p.logical_asset_id = lodge_private.placement_logical_id(
                      p_project, item.type, item.id)
                  AND p.trashed_at IS NULL AND p.purged_at IS NULL;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'item not found' USING ERRCODE = '42704';
                END IF;
                IF placement.folder_id <> p_destination THEN
                    UPDATE public.asset_folder_placements SET folder_id = p_destination
                    WHERE project_id = p_project AND asset_kind = placement.asset_kind
                      AND logical_asset_id = placement.logical_asset_id;
                    SELECT own_access_tuple_id INTO dest_tuple
                    FROM public.asset_folders WHERE id = p_destination;
                    changes := changes || jsonb_build_object(
                        'old_tuple', (SELECT own_access_tuple_id FROM public.asset_folders
                                      WHERE id = placement.folder_id),
                        'new_tuple', dest_tuple, 'items', 1
                    );
                    PERFORM lodge_private.apply_folder_contribution(
                        p_project, placement.asset_kind, placement.logical_asset_id,
                        p_destination, dest_tuple
                    );
                    PERFORM lodge_private.mark_folder_dirty(p_project, placement.folder_id);
                    PERFORM lodge_private.add_folder_content(
                        p_project, p_destination, placement.access_tuple_id
                    );
                END IF;
                moved := moved || jsonb_build_object(
                    'type', placement.asset_kind, 'id', placement.logical_asset_id,
                    'from_folder_id', placement.folder_id
                );
            END IF;
        END LOOP;
        FOR item IN
            SELECT i.id FROM jsonb_to_recordset(p_items) AS i(type text, id uuid)
            WHERE i.type = 'folder'
        LOOP
            FOR changed IN SELECT * FROM lodge_private.recompute_subtree(p_project, item.id) LOOP
                changes := changes || jsonb_build_object(
                    'old_tuple', changed.old_tuple, 'new_tuple', changed.new_tuple,
                    'items', coalesce((counts->>changed.folder_id::text)::bigint, 0)
                );
            END LOOP;
        END LOOP;
        PERFORM lodge_private.mark_folder_dirty(p_project, p_destination);
        IF p_dry_run THEN
            moved := jsonb_build_object(
                'moved', moved, 'transitions', lodge_private.transition_summary(changes)
            );
            RAISE EXCEPTION 'dry run' USING ERRCODE = 'LD001';
        END IF;
    EXCEPTION WHEN SQLSTATE 'LD001' THEN
        RETURN moved;
    END;
    RETURN jsonb_build_object('moved', moved, 'transitions', lodge_private.transition_summary(changes));
END
$fn$;
