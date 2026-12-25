-- Keep every asset in exactly one folder, carry the folder's requirement as a
-- contribution, and keep the folder visibility summary current.

-- Is the folder visible to the caller's principal? SECURITY DEFINER code cannot
-- ask the row policy, so this repeats the policy's test over the same tables.
CREATE FUNCTION lodge_private.folder_visible_to_caller(p_folder uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT public.lodge_has_access_principal() AND EXISTS (
        SELECT 1 FROM public.asset_folders f
        WHERE f.id = p_folder AND (
            f.access_tuple_id IS NULL OR f.has_open_content
            OR f.access_tuple_id IN (
                SELECT v.tuple_id FROM public.principal_visible_tuples v
                WHERE v.principal_kind = current_setting('lodge.principal_kind', true)
                  AND v.principal_id = current_setting('lodge.principal_id', true)
            )
            OR EXISTS (
                SELECT 1 FROM public.asset_folder_content_tuples c
                JOIN public.principal_visible_tuples v ON v.tuple_id = c.tuple_id
                WHERE c.folder_id = f.id
                  AND v.principal_kind = current_setting('lodge.principal_kind', true)
                  AND v.principal_id = current_setting('lodge.principal_id', true)
            )
        )
    )
$fn$;

CREATE FUNCTION lodge_private.mark_folder_dirty(p_project uuid, p_folder uuid) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO public.asset_folder_content_dirty(project_id, folder_id)
    VALUES (p_project, p_folder) ON CONFLICT DO NOTHING
$fn$;

-- Something was added below p_folder: widen the summaries of it and its
-- ancestors without rereading their contents.
CREATE FUNCTION lodge_private.add_folder_content(p_project uuid, p_folder uuid, p_tuple uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_tuple IS NULL THEN
        UPDATE public.asset_folders SET has_open_content = true
        WHERE project_id = p_project AND NOT has_open_content AND id IN (
            WITH RECURSIVE up(id, parent_id) AS (
                SELECT f.id, f.parent_id FROM public.asset_folders f WHERE f.id = p_folder
                UNION ALL
                SELECT f.id, f.parent_id FROM up JOIN public.asset_folders f ON f.id = up.parent_id
            ) SELECT id FROM up
        );
    ELSE
        INSERT INTO public.asset_folder_content_tuples(tenant_id, project_id, folder_id, tuple_id)
        WITH RECURSIVE up(id, parent_id) AS (
            SELECT f.id, f.parent_id FROM public.asset_folders f WHERE f.id = p_folder
            UNION ALL
            SELECT f.id, f.parent_id FROM up JOIN public.asset_folders f ON f.id = up.parent_id
        )
        SELECT f.tenant_id, f.project_id, f.id, p_tuple
        FROM up JOIN public.asset_folders f ON f.id = up.id
        ON CONFLICT DO NOTHING;
    END IF;
END
$fn$;

-- Rebuild one folder's summary from what is directly in it and from its child
-- folders, then continue upward while a summary changes.
CREATE FUNCTION lodge_private.refresh_folder_content(p_project uuid, p_folder uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    current_id uuid := p_folder;
    folder public.asset_folders%ROWTYPE;
    open_content boolean;
    wanted uuid[];
    changed boolean;
BEGIN
    WHILE current_id IS NOT NULL LOOP
        SELECT * INTO folder FROM public.asset_folders WHERE id = current_id;
        EXIT WHEN NOT FOUND;
        SELECT
            coalesce(bool_or(open_flag), false),
            coalesce(array_agg(DISTINCT tuple_id) FILTER (WHERE tuple_id IS NOT NULL), '{}')
        INTO open_content, wanted
        FROM (
            SELECT p.access_tuple_id IS NULL AS open_flag, p.access_tuple_id AS tuple_id
            FROM public.asset_folder_placements p
            WHERE p.folder_id = current_id AND p.purged_at IS NULL AND p.trashed_at IS NULL
            UNION ALL
            SELECT c.access_tuple_id IS NULL OR c.has_open_content, c.access_tuple_id
            FROM public.asset_folders c
            WHERE c.parent_id = current_id AND c.trashed_at IS NULL
            UNION ALL
            SELECT false, t.tuple_id
            FROM public.asset_folder_content_tuples t
            JOIN public.asset_folders c ON c.id = t.folder_id
            WHERE c.parent_id = current_id AND c.trashed_at IS NULL
        ) contents;
        changed := folder.has_open_content IS DISTINCT FROM open_content;
        IF changed THEN
            UPDATE public.asset_folders SET has_open_content = open_content WHERE id = current_id;
        END IF;
        DELETE FROM public.asset_folder_content_tuples t
        WHERE t.folder_id = current_id AND NOT (t.tuple_id = ANY (wanted));
        IF FOUND THEN
            changed := true;
        END IF;
        INSERT INTO public.asset_folder_content_tuples(tenant_id, project_id, folder_id, tuple_id)
        SELECT folder.tenant_id, folder.project_id, folder.id, w
        FROM unnest(wanted) w
        ON CONFLICT DO NOTHING;
        IF FOUND THEN
            changed := true;
        END IF;
        EXIT WHEN NOT changed AND current_id <> p_folder;
        current_id := folder.parent_id;
    END LOOP;
END
$fn$;

CREATE FUNCTION lodge_private.process_folder_dirty() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    DELETE FROM public.asset_folder_content_dirty
    WHERE project_id = NEW.project_id AND folder_id = NEW.folder_id;
    IF FOUND THEN
        PERFORM lodge_private.refresh_folder_content(NEW.project_id, NEW.folder_id);
    END IF;
    RETURN NULL;
END
$fn$;
CREATE CONSTRAINT TRIGGER lodge_process_folder_dirty AFTER INSERT ON asset_folder_content_dirty
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION lodge_private.process_folder_dirty();

-- Replace the single folder-sourced contribution of one asset. An asset sits in
-- one folder, so one folder row per target is the whole story.
CREATE FUNCTION lodge_private.apply_folder_contribution(
    p_project uuid, p_kind text, p_target uuid, p_folder uuid, p_tuple uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    logical_id uuid := lodge_private.logical_access_target(p_project, p_kind, p_target);
BEGIN
    DELETE FROM public.access_requirement_contributions
    WHERE project_id = p_project AND target_kind = p_kind AND target_id = logical_id
      AND source_kind = 'folder' AND property_name IS NULL;
    IF p_tuple IS NOT NULL THEN
        INSERT INTO public.access_requirement_contributions
            (tenant_id, project_id, target_kind, target_id, source_kind, source_id, tuple_id)
        SELECT pr.tenant_id, p_project, p_kind, logical_id, 'folder', p_folder, p_tuple
        FROM public.projects pr WHERE pr.id = p_project;
    END IF;
    PERFORM public.lodge_recompute_access_requirement(p_project, p_kind, logical_id);
END
$fn$;

-- Return an asset to the project root because its folder is in the trash. The
-- requirement it had from that folder is kept as a requirement retained on the
-- asset itself (a 'direct' contribution sourced from the asset, as a copy keeps
-- its source's), so coming back never declassifies it. Returns the change to
-- the asset's folder-derived requirement for transition reporting.
CREATE FUNCTION lodge_private.reroot_placement(
    p_project uuid, p_kind text, p_logical uuid, p_root uuid
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    target uuid := lodge_private.logical_access_target(p_project, p_kind, p_logical);
    kept uuid;
    root_tuple uuid;
BEGIN
    SELECT c.tuple_id INTO kept FROM public.access_requirement_contributions c
    WHERE c.project_id = p_project AND c.target_kind = p_kind AND c.target_id = target
      AND c.source_kind = 'folder' AND c.property_name IS NULL;
    SELECT own_access_tuple_id INTO root_tuple FROM public.asset_folders WHERE id = p_root;
    UPDATE public.asset_folder_placements SET folder_id = p_root
    WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = p_logical;
    IF kept IS NOT NULL THEN
        INSERT INTO public.access_requirement_contributions
            (tenant_id, project_id, target_kind, target_id, source_kind, source_id, tuple_id)
        SELECT pr.tenant_id, p_project, p_kind, target, 'direct', target, kept
        FROM public.projects pr WHERE pr.id = p_project
        ON CONFLICT (project_id, target_kind, target_id, property_name, source_kind, source_id)
        DO UPDATE SET tuple_id = public.lodge_combine_access_tuples(
            p_project, ARRAY[access_requirement_contributions.tuple_id, EXCLUDED.tuple_id]
        );
    END IF;
    PERFORM lodge_private.apply_folder_contribution(p_project, p_kind, p_logical, p_root, root_tuple);
    RETURN jsonb_build_object(
        'old_tuple', kept,
        'new_tuple', public.lodge_combine_access_tuples(p_project, ARRAY[kept, root_tuple]),
        'items', 1
    );
END
$fn$;

-- Which logical asset a physical row belongs to.
CREATE FUNCTION lodge_private.placement_logical_id(p_project uuid, p_kind text, p_id uuid)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(
        (SELECT i.logical_asset_id FROM lodge_private.asset_access_instances i
         WHERE i.project_id = p_project AND i.asset_kind = p_kind AND i.asset_id = p_id),
        (SELECT c.logical_resource_id FROM public.project_branch_changes c
         WHERE c.project_id = p_project AND c.resource_kind = p_kind AND c.resource_id = p_id
           AND c.logical_resource_id <> c.resource_id LIMIT 1),
        p_id
    )
$fn$;

-- AFTER INSERT, deferred to commit: the branch ledger has linked a copy to its
-- logical asset by then. A creation request may name its folder through the
-- transaction setting lodge.library_folder_id, which the request layer sets only
-- from a folder the caller can see.
CREATE FUNCTION lodge_private.place_new_asset() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text := TG_ARGV[0];
    target uuid;
    requested uuid;
    destination uuid;
    folder_tuple uuid;
    asset_tuple uuid;
    archived timestamptz;
BEGIN
    IF NEW.project_id IS NULL
       OR NOT EXISTS (SELECT 1 FROM public.projects WHERE id = NEW.project_id) THEN
        RETURN NULL;
    END IF;
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(NEW.project_id::text, 1963));
    target := lodge_private.placement_logical_id(NEW.project_id, kind, NEW.id);
    IF EXISTS (
        SELECT 1 FROM public.asset_folder_placements
        WHERE project_id = NEW.project_id AND asset_kind = kind AND logical_asset_id = target
    ) THEN
        RETURN NULL;
    END IF;
    BEGIN
        requested := NULLIF(current_setting('lodge.library_folder_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'Destination folder not found' USING ERRCODE = '42501';
    END;
    IF requested IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.asset_folders f
            WHERE f.id = requested AND f.project_id = NEW.project_id
              AND f.trashed_at IS NULL AND lodge_private.folder_visible_to_caller(f.id)
        ) THEN
            RAISE EXCEPTION 'Destination folder not found' USING ERRCODE = '42501';
        END IF;
        destination := requested;
    ELSE
        destination := lodge_private.project_root_folder(NEW.project_id);
    END IF;
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(destination::text, 1965));
    SELECT own_access_tuple_id INTO folder_tuple FROM public.asset_folders WHERE id = destination;
    EXECUTE format(
        'SELECT access_tuple_id, archived_at FROM public.%I WHERE id = $1',
        lodge_private.library_asset_table(kind)
    ) INTO asset_tuple, archived USING NEW.id;
    INSERT INTO public.asset_folder_placements
        (tenant_id, project_id, asset_kind, logical_asset_id, folder_id, access_tuple_id,
         placed_by, trashed_at, trash_id, trash_root)
    VALUES (NEW.tenant_id, NEW.project_id, kind, target, destination, asset_tuple,
            lodge_private.library_actor(),
            archived, CASE WHEN archived IS NULL THEN NULL ELSE gen_random_uuid() END,
            archived IS NOT NULL)
    ON CONFLICT DO NOTHING;
    IF folder_tuple IS NOT NULL THEN
        PERFORM lodge_private.apply_folder_contribution(
            NEW.project_id, kind, target, destination, folder_tuple
        );
    END IF;
    EXECUTE format(
        'SELECT access_tuple_id FROM public.%I WHERE id = $1',
        lodge_private.library_asset_table(kind)
    ) INTO asset_tuple USING NEW.id;
    UPDATE public.asset_folder_placements SET access_tuple_id = asset_tuple
    WHERE project_id = NEW.project_id AND asset_kind = kind AND logical_asset_id = target
      AND access_tuple_id IS DISTINCT FROM asset_tuple;
    PERFORM lodge_private.add_folder_content(NEW.project_id, destination, asset_tuple);
    RETURN NULL;
END
$fn$;

-- AFTER UPDATE OF access_tuple_id: mirror the effective tuple and rebuild the
-- summary of the folder that holds the asset.
CREATE FUNCTION lodge_private.mirror_asset_tuple() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text := TG_ARGV[0];
    logical_id uuid;
    holder uuid;
BEGIN
    IF NEW.project_id IS NULL THEN
        RETURN NULL;
    END IF;
    logical_id := lodge_private.placement_logical_id(NEW.project_id, kind, NEW.id);
    UPDATE public.asset_folder_placements
    SET access_tuple_id = NEW.access_tuple_id
    WHERE project_id = NEW.project_id AND asset_kind = kind AND logical_asset_id = logical_id
      AND access_tuple_id IS DISTINCT FROM NEW.access_tuple_id
    RETURNING folder_id INTO holder;
    IF holder IS NOT NULL THEN
        PERFORM lodge_private.add_folder_content(NEW.project_id, holder, NEW.access_tuple_id);
        PERFORM lodge_private.mark_folder_dirty(NEW.project_id, holder);
    END IF;
    UPDATE public.asset_shortcuts SET access_tuple_id = NEW.access_tuple_id
    WHERE project_id = NEW.project_id AND target_kind = kind AND target_id = logical_id
      AND access_tuple_id IS DISTINCT FROM NEW.access_tuple_id;
    RETURN NULL;
END
$fn$;

-- Archiving an asset anywhere is putting it in the trash, and restoring it is
-- taking it out, so every archive path stays in step with the Library.
CREATE FUNCTION lodge_private.sync_asset_trash() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text := TG_ARGV[0];
    logical_id uuid;
    placement public.asset_folder_placements%ROWTYPE;
    root_id uuid;
BEGIN
    IF NEW.project_id IS NULL OR (to_jsonb(NEW)->>'project_branch_id') IS NOT NULL THEN
        RETURN NULL;
    END IF;
    logical_id := lodge_private.placement_logical_id(NEW.project_id, kind, NEW.id);
    SELECT * INTO placement FROM public.asset_folder_placements
    WHERE project_id = NEW.project_id AND asset_kind = kind AND logical_asset_id = logical_id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF NEW.archived_at IS NOT NULL THEN
        IF placement.trashed_at IS NULL THEN
            UPDATE public.asset_folder_placements
            SET trashed_at = NEW.archived_at, trash_id = gen_random_uuid(), trash_root = true,
                trashed_by = lodge_private.library_actor()
            WHERE project_id = placement.project_id AND asset_kind = kind
              AND logical_asset_id = logical_id;
            PERFORM lodge_private.mark_folder_dirty(placement.project_id, placement.folder_id);
        END IF;
    ELSIF placement.trashed_at IS NOT NULL AND placement.purged_at IS NULL THEN
        root_id := placement.folder_id;
        UPDATE public.asset_folder_placements
        SET trashed_at = NULL, trash_id = NULL, trash_root = false, trashed_by = NULL
        WHERE project_id = placement.project_id AND asset_kind = kind
          AND logical_asset_id = logical_id;
        IF EXISTS (SELECT 1 FROM public.asset_folders WHERE id = placement.folder_id
                   AND trashed_at IS NOT NULL) THEN
            root_id := lodge_private.project_root_folder(placement.project_id);
            PERFORM lodge_private.reroot_placement(placement.project_id, kind, logical_id, root_id);
        END IF;
        PERFORM lodge_private.mark_folder_dirty(placement.project_id, root_id);
    END IF;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.drop_asset_placement() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text := TG_ARGV[0];
    holder uuid;
BEGIN
    IF OLD.project_id IS NULL OR EXISTS (
        SELECT 1 FROM lodge_private.asset_access_instances i
        WHERE i.project_id = OLD.project_id AND i.asset_kind = kind
          AND i.logical_asset_id = OLD.id AND i.asset_id <> OLD.id
    ) THEN
        RETURN NULL;
    END IF;
    DELETE FROM public.asset_folder_placements
    WHERE project_id = OLD.project_id AND asset_kind = kind AND logical_asset_id = OLD.id
    RETURNING folder_id INTO holder;
    IF holder IS NOT NULL THEN
        PERFORM lodge_private.mark_folder_dirty(OLD.project_id, holder);
    END IF;
    DELETE FROM public.asset_shortcuts
    WHERE project_id = OLD.project_id AND target_kind = kind AND target_id = OLD.id;
    RETURN NULL;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.folder_visible_to_caller(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.mark_folder_dirty(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.add_folder_content(uuid, uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.refresh_folder_content(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.apply_folder_contribution(uuid, text, uuid, uuid, uuid)
    FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.placement_logical_id(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.reroot_placement(uuid, text, uuid, uuid) FROM PUBLIC;
