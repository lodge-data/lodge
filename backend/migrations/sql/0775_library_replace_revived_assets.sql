-- An asset deleted forever keeps its row: purging retires the Library placement
-- and archives or deletes the asset. When something brings that same row back
-- (a connector resync, a re-ingest), the asset is placed again exactly as a new
-- asset would be. The placement row is reused so its folder change runs
-- through the My files owner trigger like any other placement change.

-- Where a request asks new assets to land: the folder it names through
-- lodge.library_folder_id, and the My files owner that folder or the request
-- implies.
CREATE FUNCTION lodge_private.requested_destination(OUT requested uuid, OUT owner uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    BEGIN
        requested := NULLIF(current_setting('lodge.library_folder_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'Destination folder not found' USING ERRCODE = '42501';
    END;
    owner := CASE WHEN requested IS NULL THEN lodge_private.library_destination_owner()
                  ELSE lodge_private.folder_owner(requested) END;
END
$fn$;

-- An explicit folder wins; work done by or for a person defaults to that
-- person's My files; automation lands in the root. System work names only
-- destinations its originating request was checked against.
CREATE FUNCTION lodge_private.new_asset_destination(
    p_project uuid, p_requested uuid, p_owner uuid
) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_requested IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.asset_folders f
            WHERE f.id = p_requested AND f.project_id = p_project
              AND f.trashed_at IS NULL AND (
                  lodge_private.folder_visible_to_caller(f.id)
                  OR (lodge_private.library_system_session()
                      AND NOT public.lodge_has_access_principal())
              )
        ) THEN
            RAISE EXCEPTION 'Destination folder not found' USING ERRCODE = '42501';
        END IF;
        RETURN p_requested;
    ELSIF p_owner IS NOT NULL THEN
        RETURN lodge_private.personal_folder(p_project, p_owner);
    END IF;
    RETURN lodge_private.project_root_folder(p_project);
END
$fn$;

-- The 0749 placement of new assets, with its destination rules moved into the
-- two functions above so a revived asset follows the same rules.
CREATE OR REPLACE FUNCTION lodge_private.place_new_asset() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    kind text := TG_ARGV[0];
    target uuid;
    requested uuid;
    owner uuid;
    destination uuid;
    folder_tuple uuid;
    asset_tuple uuid;
    archived timestamptz;
BEGIN
    IF NEW.project_id IS NULL
       OR NOT EXISTS (SELECT 1 FROM public.projects WHERE id = NEW.project_id) THEN
        RETURN NULL;
    END IF;
    SELECT d.requested, d.owner INTO requested, owner FROM lodge_private.requested_destination() d;
    -- Placing into a requirement-bearing or private folder writes access
    -- contributions, which take the project lock exclusively. Take it that way
    -- from the start: upgrading a shared hold deadlocks concurrent creators.
    IF owner IS NOT NULL OR EXISTS (
        SELECT 1 FROM public.asset_folders
        WHERE id = requested AND own_access_tuple_id IS NOT NULL
    ) THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(NEW.project_id::text, 1963));
    ELSE
        PERFORM pg_advisory_xact_lock_shared(hashtextextended(NEW.project_id::text, 1963));
    END IF;
    target := lodge_private.placement_logical_id(NEW.project_id, kind, NEW.id);
    IF EXISTS (
        SELECT 1 FROM public.asset_folder_placements
        WHERE project_id = NEW.project_id AND asset_kind = kind AND logical_asset_id = target
    ) THEN
        RETURN NULL;
    END IF;
    destination := lodge_private.new_asset_destination(NEW.project_id, requested, owner);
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
            coalesce(lodge_private.library_actor(), owner),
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

-- Is the asset's placement out of the Library (purged, or still in the trash)?
CREATE FUNCTION lodge_private.placement_retired(p_project uuid, p_kind text, p_logical uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.asset_folder_placements
        WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = p_logical
          AND (trashed_at IS NOT NULL OR purged_at IS NOT NULL)
    )
$fn$;

-- Place the live asset p_asset again when its placement is retired, by the
-- rules and locks of place_new_asset. The placement keeps its creator, and the
-- asset keeps the requirement its old
-- folder gave it, as reroot_placement keeps it, so coming back never
-- declassifies.
CREATE FUNCTION lodge_private.replace_revived_asset(p_project uuid, p_kind text, p_asset uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    relation text := lodge_private.library_asset_table(p_kind);
    target uuid := lodge_private.placement_logical_id(p_project, p_kind, p_asset);
    requested uuid;
    owner uuid;
    old_owner uuid;
    creator uuid;
    destination uuid;
    asset_tuple uuid;
    present boolean;
    archived timestamptz;
    deleted timestamptz;
BEGIN
    -- Restoring an asset from the trash has already brought its placement back.
    IF NOT lodge_private.placement_retired(p_project, p_kind, target) THEN
        RETURN;
    END IF;
    SELECT d.requested, d.owner INTO requested, owner FROM lodge_private.requested_destination() d;
    -- The folder contribution is always replaced, so the lock is exclusive.
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    IF NOT lodge_private.placement_retired(p_project, p_kind, target) THEN
        RETURN;
    END IF;
    -- A later statement may have archived or deleted the row again; deleted_at
    -- exists only on some kinds.
    EXECUTE format(
        'SELECT true, archived_at, %s FROM public.%I WHERE id = $1',
        CASE WHEN EXISTS (
            SELECT 1 FROM pg_attribute
            WHERE attrelid = format('public.%I', relation)::regclass
              AND attname = 'deleted_at' AND NOT attisdropped
        ) THEN 'deleted_at' ELSE 'NULL::timestamptz' END,
        relation
    ) INTO present, archived, deleted USING p_asset;
    IF present IS NULL OR archived IS NOT NULL OR deleted IS NOT NULL THEN
        RETURN;
    END IF;
    SELECT lodge_private.folder_owner(folder_id), placed_by INTO old_owner, creator
    FROM public.asset_folder_placements
    WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = target;
    -- Only what a person created enters their My files. Someone else's item
    -- revived by default lands in the root rather than failing the revival.
    IF requested IS NULL AND owner IS NOT NULL AND creator IS DISTINCT FROM owner
       AND creator IS NOT NULL THEN
        owner := NULL;
    END IF;
    destination := lodge_private.new_asset_destination(p_project, requested, owner);
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(destination::text, 1965));
    -- A change of My files owner runs through the placement owner trigger.
    UPDATE public.asset_folder_placements
    SET folder_id = destination,
        placed_by = coalesce(placed_by, lodge_private.library_actor(), owner), placed_at = now(),
        trashed_at = NULL, trashed_by = NULL, trash_id = NULL, trash_root = false,
        purged_at = NULL
    WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = target;
    -- Back in the same My files, the owner trigger does not fire: keep it private.
    IF owner IS NOT NULL AND old_owner IS NOT DISTINCT FROM owner THEN
        PERFORM lodge_private.library_make_private(p_project, p_kind, target, owner);
    END IF;
    PERFORM lodge_private.reroot_placement(p_project, p_kind, target, destination);
    EXECUTE format('SELECT access_tuple_id FROM public.%I WHERE id = $1', relation)
    INTO asset_tuple USING p_asset;
    UPDATE public.asset_folder_placements SET access_tuple_id = asset_tuple
    WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = target
      AND access_tuple_id IS DISTINCT FROM asset_tuple;
    PERFORM lodge_private.add_folder_content(p_project, destination, asset_tuple);
END
$fn$;

-- AFTER UPDATE to live, deferred to commit like lodge_place_new_asset: a
-- branch copy is linked to its logical asset by then, and the archive trigger
-- and a Library restore have already settled anything still in the trash, so
-- only a placement nothing else brought back is replaced.
CREATE FUNCTION lodge_private.place_revived_asset() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NEW.project_id IS NULL
       OR NOT EXISTS (SELECT 1 FROM public.projects WHERE id = NEW.project_id) THEN
        RETURN NULL;
    END IF;
    PERFORM lodge_private.replace_revived_asset(NEW.project_id, TG_ARGV[0], NEW.id);
    RETURN NULL;
END
$fn$;

-- A purged placement coming back is placed as a new asset: nobody is moving it
-- out of the My files it was deleted from, so only the destination is checked.
-- Leaving still withdraws the old owner's private sharing.
CREATE OR REPLACE FUNCTION lodge_private.placement_owner_move() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    old_owner uuid := lodge_private.folder_owner(OLD.folder_id);
    new_owner uuid := lodge_private.folder_owner(NEW.folder_id);
    revived boolean := OLD.purged_at IS NOT NULL AND NEW.purged_at IS NULL;
BEGIN
    IF old_owner IS NOT DISTINCT FROM new_owner THEN
        RETURN NULL;
    END IF;
    IF NOT revived THEN
        PERFORM lodge_private.assert_owner_actor(old_owner);
    END IF;
    PERFORM lodge_private.assert_owner_actor(new_owner);
    IF old_owner IS NOT NULL THEN
        PERFORM lodge_private.library_leave_personal(
            NEW.project_id, NEW.asset_kind, NEW.logical_asset_id, old_owner
        );
    END IF;
    IF new_owner IS NOT NULL THEN
        PERFORM lodge_private.assert_created_by_owner(NEW.placed_by, new_owner);
        PERFORM lodge_private.library_make_private(
            NEW.project_id, NEW.asset_kind, NEW.logical_asset_id, new_owner
        );
    END IF;
    RETURN NULL;
END
$fn$;

-- Watch every table lodge_place_new_asset places, for a row that becomes live:
-- archived_at, and deleted_at where the kind keeps one, both cleared.
DO $attach$
DECLARE
    placed record;
    deletable boolean;
BEGIN
    FOR placed IN
        SELECT c.relname AS relation, split_part(encode(t.tgargs, 'escape'), '\000', 1) AS kind
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND t.tgname = 'lodge_place_new_asset'
          AND t.tgfoid = 'lodge_private.place_new_asset()'::regprocedure
        ORDER BY c.relname
    LOOP
        deletable := EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = placed.relation
              AND column_name = 'deleted_at'
        );
        EXECUTE format(
            'CREATE CONSTRAINT TRIGGER lodge_place_revived_asset AFTER UPDATE ON public.%I '
            'DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (%s) '
            'EXECUTE FUNCTION lodge_private.place_revived_asset(%L)',
            placed.relation,
            CASE WHEN deletable
                THEN '(OLD.archived_at IS NOT NULL OR OLD.deleted_at IS NOT NULL) '
                     'AND NEW.archived_at IS NULL AND NEW.deleted_at IS NULL'
                ELSE 'OLD.archived_at IS NOT NULL AND NEW.archived_at IS NULL'
            END,
            placed.kind
        );
    END LOOP;
END
$attach$;

-- Repair connector output that a sync already brought back while its placement
-- stayed purged. Connector output names its connection in connector_config_id
-- or, for files, in metadata.
DO $repair$
DECLARE
    placed record;
    stranded record;
    columns text[];
    live text;
    connector text;
BEGIN
    FOR placed IN
        SELECT c.relname AS relation, split_part(encode(t.tgargs, 'escape'), '\000', 1) AS kind
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND t.tgname = 'lodge_place_new_asset'
          AND t.tgfoid = 'lodge_private.place_new_asset()'::regprocedure
        ORDER BY c.relname
    LOOP
        SELECT array_agg(column_name::text) INTO columns FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = placed.relation;
        connector := concat_ws(' OR ',
            CASE WHEN 'connector_config_id' = ANY (columns)
                THEN 't.connector_config_id IS NOT NULL' END,
            CASE WHEN 'metadata' = ANY (columns)
                THEN 'NULLIF(t.metadata->>''connector_config_id'', '''') IS NOT NULL' END);
        CONTINUE WHEN connector = '';
        live := CASE WHEN 'deleted_at' = ANY (columns)
            THEN 't.archived_at IS NULL AND t.deleted_at IS NULL' ELSE 't.archived_at IS NULL' END;
        FOR stranded IN EXECUTE format(
            'SELECT t.project_id, t.id FROM public.%I t '
            'JOIN public.asset_folder_placements p ON p.project_id = t.project_id '
            'AND p.asset_kind = $1 AND p.logical_asset_id = t.id '
            'WHERE p.purged_at IS NOT NULL AND %s AND (%s) ORDER BY t.project_id, t.id',
            placed.relation, live, connector
        ) USING placed.kind LOOP
            PERFORM lodge_private.replace_revived_asset(stranded.project_id, placed.kind, stranded.id);
        END LOOP;
    END LOOP;
END
$repair$;

REVOKE ALL ON FUNCTION lodge_private.requested_destination() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.new_asset_destination(uuid, uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.placement_retired(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.replace_revived_asset(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.place_revived_asset() FROM PUBLIC;
