-- ------------------------------------------------------------------ trash

-- The assets (kind and logical id) of the placements in some trash batches.
CREATE FUNCTION lodge_private.batch_refs(p_project uuid, p_trash uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(jsonb_agg(jsonb_build_object('kind', asset_kind, 'id', logical_asset_id)),
                    '[]'::jsonb)
    FROM public.asset_folder_placements
    WHERE project_id = p_project AND trash_id = ANY (p_trash)
$fn$;

-- Archive or unarchive listed assets. The trash state of their placements is
-- already settled, so the archive trigger finds nothing left to do.
CREATE FUNCTION lodge_private.set_assets_archived(p_project uuid, p_refs jsonb, p_archive boolean)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text;
BEGIN
    FOR kind IN SELECT DISTINCT r->>'kind' FROM jsonb_array_elements(p_refs) r LOOP
        EXECUTE format(
            'UPDATE public.%I t SET archived_at = %s '
            'WHERE t.project_id = $1 AND (t.archived_at IS NULL) = $2 AND t.id IN ('
            'SELECT (r->>''id'')::uuid FROM jsonb_array_elements($3) r WHERE r->>''kind'' = $4)',
            lodge_private.library_asset_table(kind),
            CASE WHEN p_archive THEN 'now()' ELSE 'NULL' END
        ) USING p_project, p_archive, p_refs, kind;
    END LOOP;
END
$fn$;

-- May the caller change everything a Library change would reach? With p_folder,
-- that is the folder's whole subtree (every unpurged folder, placement and
-- shortcut below it, trashed or not, since moves and trash reach them all);
-- otherwise every row of trash batch p_trash. Each folder must be visible, and
-- each placement and shortcut must be readable and each asset writable, by the
-- caller's principal. System sessions change anything.
CREATE FUNCTION lodge_private.library_contents_changeable(
    p_project uuid, p_folder uuid, p_trash uuid
) RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    folders uuid[];
    batch record;
    caller_kind text := current_setting('lodge.principal_kind', true);
    caller_id text := current_setting('lodge.principal_id', true);
BEGIN
    IF lodge_private.library_system_session() THEN
        RETURN true;
    END IF;
    IF NOT public.lodge_has_access_principal() THEN
        RETURN false;
    END IF;
    IF p_folder IS NOT NULL THEN
        SELECT coalesce(array_agg(s), '{}') INTO folders FROM lodge_private.folder_subtree(p_folder) s;
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.asset_folders f
        WHERE f.project_id = p_project AND f.purged_at IS NULL
          AND (CASE WHEN p_folder IS NOT NULL THEN f.id = ANY (folders) ELSE f.trash_id = p_trash END)
          AND NOT lodge_private.folder_visible_to_caller(f.id)
    ) OR EXISTS (
        SELECT 1 FROM (
            SELECT p.access_tuple_id FROM public.asset_folder_placements p
            WHERE p.project_id = p_project AND p.purged_at IS NULL
              AND (CASE WHEN p_folder IS NOT NULL THEN p.folder_id = ANY (folders)
                        ELSE p.trash_id = p_trash END)
            UNION ALL
            SELECT s.access_tuple_id FROM public.asset_shortcuts s
            WHERE s.project_id = p_project
              AND (CASE WHEN p_folder IS NOT NULL THEN s.folder_id = ANY (folders)
                        ELSE s.trash_id = p_trash END)
        ) reached
        WHERE reached.access_tuple_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.principal_visible_tuples v
            WHERE v.tuple_id = reached.access_tuple_id
              AND v.principal_kind = caller_kind AND v.principal_id = caller_id
        )
    ) THEN
        RETURN false;
    END IF;
    FOR batch IN
        SELECT p.asset_kind, array_agg(p.logical_asset_id) AS ids
        FROM public.asset_folder_placements p
        WHERE p.project_id = p_project AND p.purged_at IS NULL
          AND (CASE WHEN p_folder IS NOT NULL THEN p.folder_id = ANY (folders)
                    ELSE p.trash_id = p_trash END)
        GROUP BY p.asset_kind
    LOOP
        IF EXISTS (
            SELECT 1 FROM public.lodge_denied_access_operations(p_project, batch.asset_kind, batch.ids, 'read') d
            WHERE d.property_name = ''
        ) OR EXISTS (
            SELECT 1 FROM public.lodge_denied_access_operations(p_project, batch.asset_kind, batch.ids, 'write') d
            WHERE d.property_name = ''
        ) THEN
            RETURN false;
        END IF;
    END LOOP;
    RETURN true;
END
$fn$;

-- Refuse a trash batch the caller cannot change entirely. It reads as missing,
-- so a refusal does not describe what is hidden.
CREATE FUNCTION lodge_private.assert_library_batch_changeable(p_project uuid, p_trash uuid)
RETURNS void LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NOT lodge_private.library_contents_changeable(p_project, NULL, p_trash) THEN
        RAISE EXCEPTION 'item not found' USING ERRCODE = '42704';
    END IF;
END
$fn$;

-- Which of the named folders (their subtrees) and trash batches the caller may
-- not change entirely. Answers only about the supplied identifiers.
CREATE FUNCTION public.lodge_library_unchangeable(p_project uuid, p_folders uuid[], p_trash uuid[])
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.projects p WHERE p.id = p_project AND (p.tenant_id IS NULL OR
            p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid
            OR lodge_private.library_system_session())
    ) THEN
        RETURN QUERY SELECT DISTINCT i FROM unnest(coalesce(p_folders, '{}') || coalesce(p_trash, '{}')) i;
        RETURN;
    END IF;
    RETURN QUERY
    SELECT DISTINCT f FROM unnest(coalesce(p_folders, '{}')) f
    WHERE NOT lodge_private.library_contents_changeable(p_project, f, NULL)
    UNION
    SELECT DISTINCT t FROM unnest(coalesce(p_trash, '{}')) t
    WHERE NOT lodge_private.library_contents_changeable(p_project, NULL, t);
END
$fn$;

CREATE FUNCTION public.lodge_library_trash(p_project uuid, p_items jsonb, p_require_empty boolean DEFAULT false)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    item record;
    batch uuid;
    trashed jsonb := '[]'::jsonb;
    holder uuid;
    actor uuid := lodge_private.library_actor();
    stamp timestamptz := now();
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.trash', jsonb_build_array(p_project, p_items, p_require_empty)
    );
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' OR jsonb_array_length(p_items) = 0 THEN
        RAISE EXCEPTION 'nothing to trash' USING ERRCODE = '22023';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    FOR item IN SELECT i.type, i.id FROM jsonb_to_recordset(p_items) AS i(type text, id uuid) LOOP
        batch := gen_random_uuid();
        IF item.type = 'folder' THEN
            IF p_require_empty AND (
                EXISTS (SELECT 1 FROM public.asset_folders WHERE parent_id=item.id AND purged_at IS NULL)
                OR EXISTS (SELECT 1 FROM public.asset_folder_placements WHERE folder_id=item.id AND purged_at IS NULL)
                OR EXISTS (SELECT 1 FROM public.asset_shortcuts WHERE folder_id=item.id)
            ) THEN
                RAISE EXCEPTION 'The folder now contains items. Undo cannot remove it.' USING ERRCODE='23514';
            END IF;
            UPDATE public.asset_folders SET trashed_at = stamp, trashed_by = actor,
                trash_id = batch, trash_root = true, updated_at = stamp
            WHERE id = item.id AND project_id = p_project AND parent_id IS NOT NULL
              AND trashed_at IS NULL
            RETURNING parent_id INTO holder;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'folder not found' USING ERRCODE = '42704';
            END IF;
            UPDATE public.asset_folders SET trashed_at = stamp, trashed_by = actor,
                trash_id = batch, trash_root = false
            WHERE id IN (SELECT lodge_private.folder_subtree(item.id)) AND id <> item.id
              AND trashed_at IS NULL;
            UPDATE public.asset_folder_placements SET trashed_at = stamp, trashed_by = actor,
                trash_id = batch, trash_root = false
            WHERE folder_id IN (SELECT lodge_private.folder_subtree(item.id))
              AND project_id = p_project AND trashed_at IS NULL;
            UPDATE public.asset_shortcuts SET trashed_at = stamp, trash_id = batch,
                trash_root = false
            WHERE folder_id IN (SELECT lodge_private.folder_subtree(item.id))
              AND project_id = p_project AND trashed_at IS NULL;
            PERFORM lodge_private.assert_library_batch_changeable(p_project, batch);
            PERFORM lodge_private.set_assets_archived(
                p_project, lodge_private.batch_refs(p_project, ARRAY[batch]), true
            );
            PERFORM lodge_private.mark_folder_dirty(p_project, holder);
        ELSIF item.type = 'shortcut' THEN
            UPDATE public.asset_shortcuts SET trashed_at = stamp, trash_id = batch,
                trash_root = true, updated_at = stamp
            WHERE id = item.id AND project_id = p_project AND trashed_at IS NULL;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'shortcut not found' USING ERRCODE = '42704';
            END IF;
        ELSE
            UPDATE public.asset_folder_placements SET trashed_at = stamp, trashed_by = actor,
                trash_id = batch, trash_root = true
            WHERE project_id = p_project AND asset_kind = item.type
              AND logical_asset_id = lodge_private.placement_logical_id(p_project, item.type, item.id)
              AND trashed_at IS NULL AND purged_at IS NULL
            RETURNING folder_id INTO holder;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'item not found' USING ERRCODE = '42704';
            END IF;
            PERFORM lodge_private.assert_library_batch_changeable(p_project, batch);
            PERFORM lodge_private.set_assets_archived(
                p_project, lodge_private.batch_refs(p_project, ARRAY[batch]), true
            );
            PERFORM lodge_private.mark_folder_dirty(p_project, holder);
        END IF;
        trashed := trashed || jsonb_build_object('type', item.type, 'id', item.id, 'trash_id', batch);
    END LOOP;
    RETURN jsonb_build_object('trashed', trashed);
END
$fn$;

CREATE FUNCTION public.lodge_library_restore(p_project uuid, p_trash uuid[])
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    batch uuid;
    folder public.asset_folders%ROWTYPE;
    root_id uuid;
    restored jsonb := '[]'::jsonb;
    changes jsonb := '[]'::jsonb;
    changed record;
    counts jsonb;
    refs jsonb;
    stray record;
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.restore', jsonb_build_array(p_project, p_trash)
    );
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    root_id := lodge_private.project_root_folder(p_project);
    FOREACH batch IN ARRAY p_trash LOOP
        PERFORM lodge_private.assert_library_batch_changeable(p_project, batch);
        refs := lodge_private.batch_refs(p_project, ARRAY[batch]);
        SELECT * INTO folder FROM public.asset_folders
        WHERE trash_id = batch AND project_id = p_project AND trash_root;
        IF FOUND THEN
            UPDATE public.asset_folders
            SET trashed_at = NULL, trashed_by = NULL, trash_id = NULL, trash_root = false,
                updated_at = now()
            WHERE trash_id = batch AND project_id = p_project;
            IF EXISTS (SELECT 1 FROM public.asset_folders WHERE id = folder.parent_id
                       AND trashed_at IS NOT NULL) THEN
                -- Back at the root, the folder keeps the requirement its trashed
                -- parent gave it, so restoring declassifies nothing below it.
                UPDATE public.asset_folders
                SET parent_id = root_id,
                    retained_access_tuple_id = public.lodge_combine_access_tuples(
                        p_project, ARRAY[own_access_tuple_id, retained_access_tuple_id]
                    )
                WHERE id = folder.id;
                counts := lodge_private.folder_item_counts(
                    ARRAY(SELECT lodge_private.folder_subtree(folder.id))
                );
                FOR changed IN SELECT * FROM lodge_private.recompute_subtree(p_project, folder.id) LOOP
                    changes := changes || jsonb_build_object(
                        'old_tuple', changed.old_tuple, 'new_tuple', changed.new_tuple,
                        'items', coalesce((counts->>changed.folder_id::text)::bigint, 0)
                    );
                END LOOP;
            END IF;
            restored := restored || jsonb_build_object('type', 'folder', 'id', folder.id);
            PERFORM lodge_private.mark_folder_dirty(p_project, folder.id);
            PERFORM lodge_private.mark_folder_dirty(p_project, folder.parent_id);
        END IF;
        restored := restored || coalesce((
            SELECT jsonb_agg(jsonb_build_object('type', r->>'kind', 'id', r->>'id'))
            FROM jsonb_array_elements(refs) r
        ), '[]'::jsonb);
        UPDATE public.asset_folder_placements
        SET trashed_at = NULL, trashed_by = NULL, trash_id = NULL, trash_root = false
        WHERE trash_id = batch AND project_id = p_project;
        UPDATE public.asset_shortcuts
        SET trashed_at = NULL, trash_id = NULL, trash_root = false
        WHERE trash_id = batch AND project_id = p_project;
        -- Items whose folder is still in the trash return to the project root,
        -- keeping the requirement that folder gave them.
        FOR stray IN
            SELECT p.asset_kind, p.logical_asset_id FROM public.asset_folder_placements p
            JOIN public.asset_folders f ON f.id = p.folder_id
            WHERE p.project_id = p_project AND f.trashed_at IS NOT NULL AND p.trashed_at IS NULL
        LOOP
            changes := changes || lodge_private.reroot_placement(
                p_project, stray.asset_kind, stray.logical_asset_id, root_id
            );
        END LOOP;
        UPDATE public.asset_shortcuts s SET folder_id = root_id
        FROM public.asset_folders f
        WHERE s.project_id = p_project AND f.id = s.folder_id AND f.trashed_at IS NOT NULL
          AND s.trashed_at IS NULL;
        PERFORM lodge_private.set_assets_archived(p_project, refs, false);
        PERFORM lodge_private.mark_folder_dirty(p_project, root_id);
    END LOOP;
    RETURN jsonb_build_object(
        'restored', restored, 'transitions', lodge_private.transition_summary(changes)
    );
END
$fn$;

-- Remove trashed batches for good. Assets are deleted where the kind keeps a
-- deletion state and otherwise stay archived; their placement is retired.
CREATE FUNCTION lodge_private.purge_batches(p_project uuid, p_trash uuid[])
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text;
    purged integer := 0;
    relation text;
    batch uuid;
BEGIN
    FOREACH batch IN ARRAY p_trash LOOP
        PERFORM lodge_private.assert_library_batch_changeable(p_project, batch);
    END LOOP;
    FOR kind IN
        SELECT DISTINCT asset_kind FROM public.asset_folder_placements
        WHERE trash_id = ANY (p_trash) AND project_id = p_project AND purged_at IS NULL
    LOOP
        relation := lodge_private.library_asset_table(kind);
        IF EXISTS (SELECT 1 FROM information_schema.columns c
                   WHERE c.table_schema = 'public' AND c.table_name = relation
                     AND c.column_name = 'deleted_at') THEN
            EXECUTE format(
                'UPDATE public.%I t SET deleted_at = coalesce(t.deleted_at, now()) '
                'FROM public.asset_folder_placements p WHERE p.trash_id = ANY ($1) '
                'AND p.asset_kind = $2 AND p.project_id = $3 AND p.purged_at IS NULL '
                'AND t.id = p.logical_asset_id AND t.project_id = $3', relation
            ) USING p_trash, kind, p_project;
        END IF;
    END LOOP;
    UPDATE public.asset_folder_placements SET purged_at = now()
    WHERE trash_id = ANY (p_trash) AND project_id = p_project AND purged_at IS NULL;
    GET DIAGNOSTICS purged = ROW_COUNT;
    UPDATE public.asset_folders SET purged_at = now()
    WHERE trash_id = ANY (p_trash) AND project_id = p_project AND purged_at IS NULL;
    DELETE FROM public.asset_shortcuts WHERE trash_id = ANY (p_trash) AND project_id = p_project;
    RETURN purged;
END
$fn$;

CREATE FUNCTION public.lodge_library_delete_forever(p_project uuid, p_trash uuid[])
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.delete', jsonb_build_array(p_project, p_trash)
    );
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    RETURN lodge_private.purge_batches(p_project, p_trash);
END
$fn$;

-- System sweep: purge every batch trashed before the cutoff, a bounded number
-- per call. Callable only by a system session.
CREATE FUNCTION public.lodge_library_purge_expired(p_cutoff timestamptz, p_limit integer DEFAULT 200)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    batch record;
    purged integer := 0;
BEGIN
    IF NOT lodge_private.library_system_session() THEN
        RAISE EXCEPTION 'only system sessions purge the library trash' USING ERRCODE = '42501';
    END IF;
    FOR batch IN
        SELECT DISTINCT project_id, trash_id FROM (
            SELECT project_id, trash_id FROM public.asset_folder_placements
            WHERE trash_root AND purged_at IS NULL AND trashed_at < p_cutoff
            UNION
            SELECT project_id, trash_id FROM public.asset_folders
            WHERE trash_root AND purged_at IS NULL AND trashed_at < p_cutoff
            UNION
            SELECT project_id, trash_id FROM public.asset_shortcuts
            WHERE trash_root AND trashed_at < p_cutoff
        ) expired
        LIMIT p_limit
    LOOP
        PERFORM pg_advisory_xact_lock(hashtextextended(batch.project_id::text, 1963));
        purged := purged + lodge_private.purge_batches(batch.project_id, ARRAY[batch.trash_id]);
    END LOOP;
    RETURN purged;
END
$fn$;

DO $revoke$
DECLARE
    signature text;
BEGIN
    FOREACH signature IN ARRAY ARRAY[
        'public.lodge_library_root(uuid)',
        'public.lodge_library_create_folder(uuid, uuid, text)',
        'public.lodge_library_rename_folder(uuid, uuid, text)',
        'public.lodge_library_ensure_paths(uuid, uuid, text[])',
        'public.lodge_library_create_shortcut(uuid, uuid, text, uuid, text)',
        'public.lodge_library_rename_shortcut(uuid, uuid, text)',
        'public.lodge_library_move(uuid, jsonb, uuid, boolean)',
        'public.lodge_library_set_folder_access(uuid, uuid, jsonb, uuid[], boolean)',
        'public.lodge_library_trash(uuid, jsonb, boolean)',
        'public.lodge_library_access_names(uuid, uuid[])',
        'public.lodge_library_access_vocabulary(uuid)',
        'public.lodge_library_item_access(uuid, text, uuid, text, text)',
        'public.lodge_library_restore(uuid, uuid[])',
        'public.lodge_library_delete_forever(uuid, uuid[])',
        'public.lodge_library_purge_expired(timestamptz, integer)',
        'public.lodge_library_unchangeable(uuid, uuid[], uuid[])',
        'lodge_private.library_contents_changeable(uuid, uuid, uuid)',
        'lodge_private.assert_library_batch_changeable(uuid, uuid)',
        'lodge_private.lock_folders(uuid[])',
        'lodge_private.folder_subtree(uuid)',
        'lodge_private.sync_folder_placements(uuid, uuid)',
        'lodge_private.recompute_subtree(uuid, uuid)',
        'lodge_private.transition_summary(jsonb)',
        'lodge_private.folder_item_counts(uuid[])',
        'lodge_private.new_folder(uuid, uuid, text)',
        'lodge_private.set_assets_archived(uuid, jsonb, boolean)',
        'lodge_private.batch_refs(uuid, uuid[])',
        'lodge_private.purge_batches(uuid, uuid[])'
    ] LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', signature);
    END LOOP;
END
$revoke$;
