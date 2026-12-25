-- My files: one owner-only folder per person per project, under the Library
-- root. Items placed in it are private to the owner through canonical asset
-- sharing (a sharing list of just the owner), so sharing one item widens only
-- that item. The folder itself is visible to its owner alone; administrators
-- have no exemption. A deactivated member's folder becomes "Former members /
-- <name>", a folder whose requirement only project administrators hold.

ALTER TABLE public.asset_folders
    ADD COLUMN kind text NOT NULL DEFAULT 'folder'
        CHECK (kind IN ('folder', 'personal', 'former_members', 'former_member')),
    -- Set on a personal folder and every folder below it. Users are never
    -- referenced by key here: deleting a user enqueues offboarding instead.
    ADD COLUMN owner_user_id uuid,
    ADD COLUMN former_owner_id uuid,
    ADD CONSTRAINT asset_folders_personal_owner CHECK (
        (kind <> 'personal' OR owner_user_id IS NOT NULL)
        AND (kind IN ('folder', 'personal') OR owner_user_id IS NULL)
        AND ((kind = 'former_member') = (former_owner_id IS NOT NULL))
    ) NOT VALID;
CREATE UNIQUE INDEX uq_asset_folders_personal ON public.asset_folders(project_id, owner_user_id)
    WHERE kind = 'personal';
CREATE UNIQUE INDEX uq_asset_folders_former_members ON public.asset_folders(project_id)
    WHERE kind = 'former_members';
CREATE INDEX ix_asset_folders_owner ON public.asset_folders(owner_user_id)
    WHERE owner_user_id IS NOT NULL;

-- A personal subtree is visible only to its owner.
CREATE POLICY lodge_folder_owner ON public.asset_folders AS RESTRICTIVE FOR SELECT USING (
    owner_user_id IS NULL OR (
        current_setting('lodge.principal_kind', true) = 'user'
        AND owner_user_id::text = current_setting('lodge.principal_id', true)
    )
);

-- Definer code repeats the row policies, including the owner test.
CREATE OR REPLACE FUNCTION lodge_private.folder_visible_to_caller(p_folder uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT public.lodge_has_access_principal() AND EXISTS (
        SELECT 1 FROM public.asset_folders f
        WHERE f.id = p_folder
          AND (f.owner_user_id IS NULL OR (
              current_setting('lodge.principal_kind', true) = 'user'
              AND f.owner_user_id::text = current_setting('lodge.principal_id', true)))
          AND (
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

CREATE FUNCTION lodge_private.folder_owner(p_folder uuid) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT owner_user_id FROM public.asset_folders WHERE id = p_folder
$fn$;

-- Crossing a My files boundary is the owner's decision. Offboarding and other
-- system work run outside the request role.
CREATE FUNCTION lodge_private.assert_owner_actor(p_owner uuid) RETURNS void
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_owner IS NOT NULL AND NOT lodge_private.library_system_session()
       AND lodge_private.library_actor() IS DISTINCT FROM p_owner THEN
        RAISE EXCEPTION 'Only the owner can move items into or out of My files'
            USING ERRCODE = '42501';
    END IF;
END
$fn$;

-- Structure of the special folders, and owner inheritance down a personal tree.
CREATE FUNCTION lodge_private.folder_kind_integrity() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    parent public.asset_folders%ROWTYPE;
    system boolean := lodge_private.library_system_session();
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.kind IS DISTINCT FROM OLD.kind AND NOT system THEN
        RAISE EXCEPTION 'a folder cannot change kind' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.kind IN ('personal', 'former_members') AND NOT system AND (
        NEW.name IS DISTINCT FROM OLD.name OR NEW.parent_id IS DISTINCT FROM OLD.parent_id
        OR NEW.trashed_at IS DISTINCT FROM OLD.trashed_at
    ) THEN
        RAISE EXCEPTION 'This folder cannot be renamed, moved or trashed' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.kind = 'former_member' AND NOT system
       AND NEW.parent_id IS DISTINCT FROM OLD.parent_id THEN
        RAISE EXCEPTION 'This folder cannot be moved' USING ERRCODE = '42501';
    END IF;
    IF NEW.parent_id IS NULL THEN
        IF NEW.kind <> 'folder' THEN
            RAISE EXCEPTION 'the Library root is an ordinary folder' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO parent FROM public.asset_folders WHERE id = NEW.parent_id;
    IF NEW.kind IN ('personal', 'former_members') AND parent.parent_id IS NOT NULL THEN
        RAISE EXCEPTION 'this folder belongs directly under the Library root' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind = 'former_member' AND parent.kind <> 'former_members' THEN
        RAISE EXCEPTION 'a former member folder belongs in Former members' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind = 'folder' THEN
        IF TG_OP = 'UPDATE' AND NEW.parent_id IS DISTINCT FROM OLD.parent_id THEN
            PERFORM lodge_private.assert_owner_actor(OLD.owner_user_id);
            PERFORM lodge_private.assert_owner_actor(parent.owner_user_id);
        ELSIF TG_OP = 'INSERT' THEN
            PERFORM lodge_private.assert_owner_actor(parent.owner_user_id);
        END IF;
        NEW.owner_user_id := parent.owner_user_id;
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_folder_kind_integrity BEFORE INSERT OR UPDATE OF
    parent_id, kind, owner_user_id, name, trashed_at
ON public.asset_folders FOR EACH ROW EXECUTE FUNCTION lodge_private.folder_kind_integrity();

-- Only what a person created can enter their My files: otherwise moving a
-- teammate's item there would make it private and hide it from the project.
CREATE FUNCTION lodge_private.assert_created_by_owner(p_creator uuid, p_owner uuid) RETURNS void
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NOT lodge_private.library_system_session() AND p_creator IS DISTINCT FROM p_owner THEN
        RAISE EXCEPTION 'Only items you created can move into My files' USING ERRCODE = '42501';
    END IF;
END
$fn$;

-- A folder that leaves (or joins) a personal tree hands its new owner, or none,
-- to its children. Items leaving a personal tree lose their private sharing;
-- items joining one become private to the owner.
CREATE FUNCTION lodge_private.folder_owner_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    item record;
BEGIN
    IF OLD.owner_user_id IS NULL AND NEW.owner_user_id IS NOT NULL THEN
        PERFORM lodge_private.assert_created_by_owner(NEW.created_by, NEW.owner_user_id);
    END IF;
    UPDATE public.asset_folders SET owner_user_id = NEW.owner_user_id
    WHERE parent_id = NEW.id AND kind = 'folder'
      AND owner_user_id IS DISTINCT FROM NEW.owner_user_id;
    FOR item IN
        SELECT p.asset_kind, p.logical_asset_id, p.placed_by FROM public.asset_folder_placements p
        WHERE p.folder_id = NEW.id AND p.purged_at IS NULL
        ORDER BY p.asset_kind, p.logical_asset_id
    LOOP
        IF OLD.owner_user_id IS NOT NULL THEN
            PERFORM lodge_private.library_leave_personal(
                NEW.project_id, item.asset_kind, item.logical_asset_id, OLD.owner_user_id
            );
        END IF;
        IF NEW.owner_user_id IS NOT NULL THEN
            PERFORM lodge_private.assert_created_by_owner(item.placed_by, NEW.owner_user_id);
            PERFORM lodge_private.library_make_private(
                NEW.project_id, item.asset_kind, item.logical_asset_id, NEW.owner_user_id
            );
        END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;
-- No column list: a move sets only parent_id, and the BEFORE trigger derives
-- the new owner, which an UPDATE OF owner_user_id trigger would not see.
CREATE TRIGGER lodge_folder_owner_changed AFTER UPDATE ON public.asset_folders
FOR EACH ROW WHEN (OLD.owner_user_id IS DISTINCT FROM NEW.owner_user_id)
EXECUTE FUNCTION lodge_private.folder_owner_changed();

-- Every placement entering a personal tree is private to the owner, unless it
-- already has its own sharing list. A placement moved across the boundary
-- needs the owner as actor, and loses its private sharing on the way out
-- unless the move keeps it.
CREATE FUNCTION lodge_private.placement_owner_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    owner uuid := lodge_private.folder_owner(NEW.folder_id);
BEGIN
    IF owner IS NOT NULL THEN
        PERFORM lodge_private.assert_owner_actor(owner);
        PERFORM lodge_private.library_make_private(
            NEW.project_id, NEW.asset_kind, NEW.logical_asset_id, owner
        );
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_placement_owner_insert AFTER INSERT ON public.asset_folder_placements
FOR EACH ROW EXECUTE FUNCTION lodge_private.placement_owner_insert();

CREATE FUNCTION lodge_private.placement_owner_move() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    old_owner uuid := lodge_private.folder_owner(OLD.folder_id);
    new_owner uuid := lodge_private.folder_owner(NEW.folder_id);
BEGIN
    IF old_owner IS NOT DISTINCT FROM new_owner THEN
        RETURN NULL;
    END IF;
    PERFORM lodge_private.assert_owner_actor(old_owner);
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
CREATE TRIGGER lodge_placement_owner_move AFTER UPDATE OF folder_id ON public.asset_folder_placements
FOR EACH ROW WHEN (OLD.folder_id IS DISTINCT FROM NEW.folder_id)
EXECUTE FUNCTION lodge_private.placement_owner_move();

-- A shortcut to a folder in someone's My files can only live in that same
-- My files; elsewhere its name would describe a folder others cannot see.
CREATE FUNCTION lodge_private.shortcut_owner_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    target_owner uuid;
BEGIN
    IF NEW.target_kind <> 'folder' THEN
        RETURN NEW;
    END IF;
    target_owner := lodge_private.folder_owner(NEW.target_id);
    IF target_owner IS NOT NULL
       AND lodge_private.folder_owner(NEW.folder_id) IS DISTINCT FROM target_owner THEN
        RAISE EXCEPTION 'A shortcut to a folder in My files must stay in My files'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_shortcut_owner_guard BEFORE INSERT OR UPDATE OF folder_id, target_id
ON public.asset_shortcuts FOR EACH ROW EXECUTE FUNCTION lodge_private.shortcut_owner_guard();

-- Shortcuts kept in someone's My files are theirs alone: hidden from everyone
-- else whatever they point at, and changed only by the owner.
CREATE FUNCTION public.lodge_library_folder_admits_caller(p_folder uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce((
        SELECT f.owner_user_id IS NULL OR (
            current_setting('lodge.principal_kind', true) = 'user'
            AND f.owner_user_id::text = current_setting('lodge.principal_id', true))
        FROM public.asset_folders f WHERE f.id = p_folder
    ), true)
$fn$;
CREATE POLICY lodge_shortcut_owner ON public.asset_shortcuts AS RESTRICTIVE FOR SELECT
USING (public.lodge_library_folder_admits_caller(folder_id));

CREATE FUNCTION lodge_private.shortcut_owner_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    -- Cascades from deleting a whole project run below a top-level statement.
    IF pg_trigger_depth() > 1 THEN
        RETURN coalesce(NEW, OLD);
    END IF;
    PERFORM lodge_private.assert_owner_actor(lodge_private.folder_owner(OLD.folder_id));
    IF TG_OP = 'UPDATE' AND NEW.folder_id IS DISTINCT FROM OLD.folder_id THEN
        PERFORM lodge_private.assert_owner_actor(lodge_private.folder_owner(NEW.folder_id));
    END IF;
    RETURN coalesce(NEW, OLD);
END
$fn$;
CREATE TRIGGER lodge_shortcut_owner_change BEFORE UPDATE OR DELETE ON public.asset_shortcuts
FOR EACH ROW EXECUTE FUNCTION lodge_private.shortcut_owner_change();

-- A sharing dimension admits exactly the recipients its own sharing source
-- manages. No hand-written grant rule can name one, so an administrator cannot
-- grant themselves another person's private or shared item.
CREATE FUNCTION lodge_private.sharing_rule_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    scope jsonb;
    dimension public.access_dimensions%ROWTYPE;
    source text;
BEGIN
    IF NEW.kind <> 'grant' THEN
        RETURN NEW;
    END IF;
    FOR scope IN SELECT value FROM jsonb_array_elements(coalesce(NEW.definition->'scopes', '[]'::jsonb)) LOOP
        SELECT * INTO dimension FROM public.access_dimensions
        WHERE id = (scope->>'dimension_id')::uuid AND project_id = NEW.project_id;
        IF NOT FOUND THEN
            CONTINUE;
        END IF;
        source := NULL;
        IF dimension.key LIKE 'sharing\_%' THEN
            source := substr(dimension.key, 9);
        ELSE
            SELECT replace(a.policy_id::text, '-', '') INTO source
            FROM lodge_private.access_retirement_sources a
            WHERE a.project_id = NEW.project_id AND a.source_kind = 'audience_policy'
              AND a.dimension_id = dimension.id
            LIMIT 1;
        END IF;
        IF source IS NULL THEN
            CONTINUE;
        END IF;
        IF NEW.managed_for IS NULL
           OR split_part(NEW.managed_for, ':', 1) NOT IN ('sharing', 'audience')
           OR replace(split_part(NEW.managed_for, ':', 2), '-', '') <> source
           OR coalesce(scope->>'whole_dimension', 'false') <> 'false'
           -- A recipient rule names exactly the principal its key records.
           OR (split_part(NEW.managed_for, ':', 1) = 'sharing' AND (
               split_part(NEW.managed_for, ':', 4) IS DISTINCT FROM coalesce(
                   NEW.definition#>>'{selector,principal_id}',
                   NEW.definition#>>'{selector,selector_id}')
               OR split_part(NEW.managed_for, ':', 3) IS DISTINCT FROM CASE
                   WHEN NEW.definition#>>'{selector,source}' = 'direct'
                   THEN NEW.definition#>>'{selector,principal_kind}'
                   ELSE NEW.definition#>>'{selector,source}' END)) THEN
            RAISE EXCEPTION 'Sharing recipients are managed from the item''s Share dialog'
                USING ERRCODE = '42501';
        END IF;
    END LOOP;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_sharing_rule_guard BEFORE INSERT OR UPDATE OF definition, managed_for, kind
ON public.access_rules FOR EACH ROW EXECUTE FUNCTION lodge_private.sharing_rule_guard();

-- Rule names identify hand-written rules. Managed rules are identified by
-- managed_for, and two items shared with one person share a display name.
ALTER TABLE public.access_rules DROP CONSTRAINT access_rules_project_id_name_key;
CREATE UNIQUE INDEX access_rules_project_id_name_key ON public.access_rules(project_id, name)
    WHERE managed_for IS NULL;

REVOKE ALL ON FUNCTION lodge_private.folder_owner(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.assert_owner_actor(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.assert_created_by_owner(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.folder_kind_integrity() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.folder_owner_changed() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.placement_owner_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.placement_owner_move() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.shortcut_owner_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.shortcut_owner_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_rule_guard() FROM PUBLIC;
