-- Private-by-default sharing, the My files folder itself, default placement,
-- Shared with me, and offboarding to Former members.

-- Make one item private to its owner: the exact rows a restricted sharing
-- decision naming only the owner would write, plus the owner's grant, so the
-- creator can open the item in the transaction that created it.
CREATE FUNCTION lodge_private.library_make_private(
    p_project uuid, p_kind text, p_asset uuid, p_owner uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    tenant uuid;
    rule uuid := gen_random_uuid();
    requirement uuid;
    previous text;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT * INTO source FROM lodge_private.sharing_source(p_project, p_kind, p_asset);
    IF EXISTS (
        SELECT 1 FROM public.access_requirement_contributions c
        WHERE c.project_id = p_project AND c.target_kind = p_kind
          AND c.target_id = source.logical_id AND c.source_kind = 'direct'
          AND c.source_id = source.source_id
    ) THEN
        RETURN;
    END IF;
    -- Never leave an item open in the My files of someone who has left.
    IF NOT coalesce(lodge_private.sharing_principal_current(p_project, 'user', p_owner), false) THEN
        RAISE EXCEPTION 'The owner of this My files is no longer active' USING ERRCODE = '42501';
    END IF;
    previous := lodge_private.sharing_revision(p_project, p_kind, p_asset);
    SELECT tenant_id INTO tenant FROM public.projects WHERE id = p_project;
    IF source.dimension_id IS NULL THEN
        source.dimension_id := gen_random_uuid();
        source.key_id := gen_random_uuid();
        INSERT INTO public.access_dimensions(id, tenant_id, project_id, kind, key, name)
        VALUES (source.dimension_id, tenant, p_project, 'scope',
                'sharing_' || replace(source.source_id::text, '-', ''), 'Shared recipients');
        INSERT INTO public.access_keys(id, tenant_id, project_id, dimension_id, value, name)
        VALUES (source.key_id, tenant, p_project, source.dimension_id, 'admitted', 'Shared recipient');
    END IF;
    INSERT INTO public.access_rules(id, tenant_id, project_id, kind, name, definition, managed_for,
                                    applied_version, created_by, updated_by)
    VALUES (rule, tenant, p_project, 'grant',
            'Shared with ' || lodge_private.sharing_principal_label(p_project, 'user', p_owner),
            jsonb_build_object('kind', 'grant',
                'selector', jsonb_build_object('source', 'direct', 'principal_kind', 'user',
                                               'principal_id', p_owner::text),
                'scopes', jsonb_build_array(jsonb_build_object(
                    'dimension_id', source.dimension_id,
                    'values', jsonb_build_object('source', 'constant',
                                                 'values', jsonb_build_array('admitted')))),
                'clearances', '[]'::jsonb),
            'sharing:' || source.source_id::text || ':user:' || p_owner::text,
            1, p_owner, p_owner);
    INSERT INTO public.access_principal_grants
        (tenant_id, project_id, principal_kind, principal_id, key_id, source_kind, source_id)
    VALUES (tenant, p_project, 'user', p_owner::text, source.key_id, 'direct', rule);
    requirement := public.lodge_intern_access_tuple(p_project, jsonb_build_array(jsonb_build_object(
        'dimension_id', source.dimension_id, 'acceptable_keys', jsonb_build_array(source.key_id))),
        ARRAY[]::uuid[]);
    PERFORM public.lodge_set_access_contributions(p_project, 'direct', source.source_id,
        jsonb_build_array(jsonb_build_object(
            'target_kind', p_kind, 'target_id', source.logical_id, 'tuple_id', requirement)));
    INSERT INTO lodge_private.access_sharing_decisions
        (project_id, source_id, target_kind, target_id, actor_id, previous_revision, decision)
    VALUES (p_project, source.source_id, p_kind, source.logical_id, p_owner, previous,
            lodge_private.sharing_state(p_project, p_kind, p_asset));
END
$fn$;

-- An item leaving My files opens to its new folder's audience: its sharing
-- restriction and recipients are withdrawn, exactly as saving an unrestricted
-- share would. A move that asks to keep the sharing list sets
-- lodge.library_keep_sharing for its transaction.
CREATE FUNCTION lodge_private.library_leave_personal(
    p_project uuid, p_kind text, p_asset uuid, p_owner uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    managed record;
    previous text;
BEGIN
    IF current_setting('lodge.library_keep_sharing', true) = 'on' THEN
        RETURN;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT * INTO source FROM lodge_private.sharing_source(p_project, p_kind, p_asset);
    IF NOT EXISTS (
        SELECT 1 FROM public.access_requirement_contributions c
        WHERE c.project_id = p_project AND c.target_kind = p_kind
          AND c.target_id = source.logical_id AND c.source_kind = 'direct'
          AND c.source_id = source.source_id
    ) THEN
        RETURN;
    END IF;
    previous := lodge_private.sharing_revision(p_project, p_kind, p_asset);
    FOR managed IN SELECT * FROM lodge_private.sharing_rules(p_project, source.source_id) LOOP
        DELETE FROM public.access_principal_grants
        WHERE project_id = p_project AND source_id = managed.id;
        DELETE FROM public.access_rules WHERE project_id = p_project AND id = managed.id;
    END LOOP;
    UPDATE public.access_work
    SET status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE 'cancelling' END,
        finished_at = CASE WHEN status = 'queued' THEN now() ELSE NULL END
    WHERE project_id = p_project AND kind = 'sharing_apply'
      AND payload->>'sharing_source' = source.source_id::text
      AND status IN ('queued', 'running');
    PERFORM public.lodge_set_access_contributions(p_project, 'direct', source.source_id,
        jsonb_build_array(jsonb_build_object(
            'target_kind', p_kind, 'target_id', source.logical_id, 'tuple_id', NULL)));
    INSERT INTO lodge_private.access_sharing_decisions
        (project_id, source_id, target_kind, target_id, actor_id, previous_revision, decision)
    VALUES (p_project, source.source_id, p_kind, source.logical_id,
            coalesce(lodge_private.library_actor(), p_owner), previous,
            lodge_private.sharing_state(p_project, p_kind, p_asset));
END
$fn$;

-- The person's My files folder in a project, created on first use.
CREATE FUNCTION lodge_private.personal_folder(p_project uuid, p_owner uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    folder uuid;
    root uuid;
    own_tuple uuid;
BEGIN
    SELECT id INTO folder FROM public.asset_folders
    WHERE project_id = p_project AND kind = 'personal' AND owner_user_id = p_owner;
    IF folder IS NOT NULL THEN
        RETURN folder;
    END IF;
    root := lodge_private.project_root_folder(p_project);
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(root::text, 1965));
    INSERT INTO public.asset_folders
        (tenant_id, project_id, parent_id, name, kind, owner_user_id, created_by)
    SELECT p.tenant_id, p.id, root, 'My files', 'personal', p_owner, p_owner
    FROM public.projects p WHERE p.id = p_project
    ON CONFLICT (project_id, owner_user_id) WHERE kind = 'personal' DO NOTHING
    RETURNING id INTO folder;
    IF folder IS NULL THEN
        SELECT id INTO STRICT folder FROM public.asset_folders
        WHERE project_id = p_project AND kind = 'personal' AND owner_user_id = p_owner;
        RETURN folder;
    END IF;
    own_tuple := lodge_private.folder_tuple(p_project, folder);
    IF own_tuple IS NOT NULL THEN
        UPDATE public.asset_folders SET own_access_tuple_id = own_tuple WHERE id = folder;
    END IF;
    PERFORM lodge_private.add_folder_content(p_project, root, own_tuple);
    RETURN folder;
END
$fn$;

CREATE FUNCTION public.lodge_library_personal_folder(p_project uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    actor uuid;
BEGIN
    PERFORM lodge_private.assert_library_caller(
        p_project, 'library.personal', jsonb_build_array(p_project)
    );
    actor := lodge_private.library_actor();
    IF actor IS NULL THEN
        RAISE EXCEPTION 'Only people have My files' USING ERRCODE = '42501';
    END IF;
    RETURN lodge_private.personal_folder(p_project, actor);
END
$fn$;

-- Whose My files a new asset defaults to: the acting person, or for system
-- work the person whose request queued it.
CREATE FUNCTION lodge_private.library_destination_owner() RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF current_setting('lodge.library_destination', true) IS DISTINCT FROM 'personal' THEN
        RETURN NULL;
    END IF;
    IF lodge_private.library_actor() IS NOT NULL THEN
        RETURN lodge_private.library_actor();
    END IF;
    IF lodge_private.library_system_session() THEN
        RETURN NULLIF(current_setting('lodge.library_owner_id', true), '')::uuid;
    END IF;
    RETURN NULL;
EXCEPTION WHEN invalid_text_representation THEN
    RAISE EXCEPTION 'Destination owner not found' USING ERRCODE = '42501';
END
$fn$;

-- New assets: an explicit folder wins; work done by or for a person defaults
-- to that person's My files; automation lands in the root. System work names
-- only destinations its originating request was checked against.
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
    BEGIN
        requested := NULLIF(current_setting('lodge.library_folder_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'Destination folder not found' USING ERRCODE = '42501';
    END;
    owner := CASE WHEN requested IS NULL THEN lodge_private.library_destination_owner()
                  ELSE lodge_private.folder_owner(requested) END;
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
    IF requested IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.asset_folders f
            WHERE f.id = requested AND f.project_id = NEW.project_id
              AND f.trashed_at IS NULL AND (
                  lodge_private.folder_visible_to_caller(f.id)
                  OR (lodge_private.library_system_session()
                      AND NOT public.lodge_has_access_principal())
              )
        ) THEN
            RAISE EXCEPTION 'Destination folder not found' USING ERRCODE = '42501';
        END IF;
        destination := requested;
    ELSIF owner IS NOT NULL THEN
        destination := lodge_private.personal_folder(NEW.project_id, owner);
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

-- Items shared with the caller, directly or through one of their groups or
-- project roles, wherever they live, excluding the caller's own. Membership is
-- worked out here from the caller's own identity. Returns item references
-- only; callers read the items through the policed tables.
CREATE FUNCTION public.lodge_library_shared_with_me(
    p_project uuid, p_limit integer, p_offset integer
) RETURNS TABLE (
    asset_kind text, asset_id uuid, shared_at timestamptz, owner_id uuid, owner_name text
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    WITH actor AS (
        SELECT u.id, p.tenant_id FROM public.users u
        JOIN public.projects p ON p.id = p_project
        WHERE u.id = lodge_private.library_actor() AND u.is_active
          AND (u.is_admin OR u.tenant_id IS NOT DISTINCT FROM p.tenant_id)
          AND (nullif(current_setting('lodge.tenant_id', true), '') IS NULL
               OR p.tenant_id::text = current_setting('lodge.tenant_id', true))
    ), my_groups AS (
        SELECT gm.group_id FROM public.group_members gm
        JOIN public.groups g ON g.id = gm.group_id
        CROSS JOIN actor a
        WHERE gm.user_id = a.id AND g.tenant_id IS NOT DISTINCT FROM a.tenant_id
          AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM a.tenant_id)
    ), held AS (
        SELECT m.role_id FROM public.project_members m, actor a
        WHERE m.project_id = p_project AND m.user_id = a.id
        UNION SELECT pg.role_id FROM public.project_group_members pg
        WHERE pg.project_id = p_project AND pg.group_id IN (SELECT group_id FROM my_groups)
        UNION SELECT t.role_id FROM public.tenant_role_grants t, actor a
        WHERE t.user_id = a.id AND t.tenant_id IS NOT DISTINCT FROM a.tenant_id
        UNION SELECT t.role_id FROM public.tenant_role_grants t, actor a
        WHERE t.group_id IN (SELECT group_id FROM my_groups)
          AND t.tenant_id IS NOT DISTINCT FROM a.tenant_id
    ), my_roles AS (
        SELECT r.id FROM public.role_definitions r JOIN held h ON h.role_id = r.id, actor a
        WHERE (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
          AND (r.project_id IS NULL OR r.project_id = p_project)
    ), mine AS (
        SELECT r.managed_for, r.created_at
        FROM public.access_rules r, actor a
        WHERE r.project_id = p_project AND r.kind = 'grant' AND r.enabled
          AND r.created_by IS DISTINCT FROM a.id
          AND split_part(r.managed_for, ':', 1) IN ('sharing', 'audience')
          AND (
              (r.definition#>>'{selector,source}' = 'direct'
               AND r.definition#>>'{selector,principal_kind}' = 'user'
               AND r.definition#>>'{selector,principal_id}' = a.id::text)
              OR (r.definition#>>'{selector,source}' = 'group'
                  AND r.definition#>>'{selector,selector_id}' IN (
                      SELECT group_id::text FROM my_groups))
              OR (r.definition#>>'{selector,source}' = 'role'
                  AND r.definition#>>'{selector,selector_id}' IN (
                      SELECT id::text FROM my_roles))
          )
    ), sources AS (
        SELECT split_part(managed_for, ':', 2)::uuid AS source_id, max(created_at) AS shared_at
        FROM mine GROUP BY 1
    ), targets AS (
        SELECT DISTINCT ON (d.source_id) d.source_id, d.target_kind, d.target_id
        FROM lodge_private.access_sharing_decisions d JOIN sources s ON s.source_id = d.source_id
        WHERE d.project_id = p_project
        ORDER BY d.source_id, d.recorded_at DESC
    ), legacy AS (
        SELECT a.policy_id AS source_id, a.source_snapshot->>'asset_kind' AS target_kind,
               lodge_private.logical_access_target(p_project, a.source_snapshot->>'asset_kind',
                   (a.source_snapshot->>'asset_id')::uuid) AS target_id
        FROM lodge_private.access_retirement_sources a JOIN sources s ON s.source_id = a.policy_id
        WHERE a.project_id = p_project AND a.source_kind = 'audience_policy'
          AND NOT EXISTS (SELECT 1 FROM targets t WHERE t.source_id = a.policy_id)
    ), found AS (
        SELECT * FROM targets UNION ALL SELECT * FROM legacy
    )
    SELECT p.asset_kind, p.logical_asset_id, s.shared_at, o.owner,
           CASE WHEN o.owner IS NULL THEN NULL
                ELSE lodge_private.sharing_principal_label(p_project, 'user', o.owner) END
    FROM found t
    JOIN sources s ON s.source_id = t.source_id
    JOIN public.asset_folder_placements p
      ON p.project_id = p_project AND p.asset_kind = t.target_kind
     AND p.logical_asset_id = t.target_id AND p.trashed_at IS NULL AND p.purged_at IS NULL
    JOIN public.asset_folders f ON f.id = p.folder_id
    CROSS JOIN actor a
    CROSS JOIN LATERAL (SELECT coalesce(f.owner_user_id, p.placed_by) AS owner) o
    WHERE f.owner_user_id IS DISTINCT FROM a.id AND p.placed_by IS DISTINCT FROM a.id
    ORDER BY s.shared_at DESC, p.asset_kind, p.logical_asset_id
    LIMIT least(greatest(p_limit, 1), 501) OFFSET greatest(p_offset, 0)
$fn$;

-- The owner of an item in My files, as the owner or system work sees it.
-- Owners manage their own items' sharing without the project's sharing
-- capability, as in Drive; anyone else learns nothing here.
CREATE FUNCTION public.lodge_library_item_owner(p_project uuid, p_kind text, p_asset uuid)
RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT f.owner_user_id FROM public.asset_folder_placements p
    JOIN public.asset_folders f ON f.id = p.folder_id
    WHERE p.project_id = p_project AND p.asset_kind = p_kind
      AND p.logical_asset_id = lodge_private.placement_logical_id(p_project, p_kind, p_asset)
      AND p.purged_at IS NULL AND f.owner_user_id IS NOT NULL
      AND (lodge_private.library_system_session()
           OR f.owner_user_id = lodge_private.library_actor())
$fn$;

-- "Former members": one folder per project whose requirement is held only by
-- people with the project's member-management capability (its administrators).
CREATE FUNCTION lodge_private.former_members_folder(p_project uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    folder uuid;
    root uuid;
    tenant uuid;
    dimension uuid;
    admitted uuid;
    own_tuple uuid;
BEGIN
    SELECT id INTO folder FROM public.asset_folders
    WHERE project_id = p_project AND kind = 'former_members';
    IF folder IS NOT NULL THEN
        RETURN folder;
    END IF;
    SELECT tenant_id INTO tenant FROM public.projects WHERE id = p_project;
    SELECT d.id, k.id INTO dimension, admitted FROM public.access_dimensions d
    JOIN public.access_keys k ON k.dimension_id = d.id AND k.value = 'admitted'
    WHERE d.project_id = p_project AND d.key = 'library_former_members';
    IF dimension IS NULL THEN
        dimension := gen_random_uuid();
        admitted := gen_random_uuid();
        INSERT INTO public.access_dimensions(id, tenant_id, project_id, kind, key, name)
        VALUES (dimension, tenant, p_project, 'scope', 'library_former_members', 'Former members');
        INSERT INTO public.access_keys(id, tenant_id, project_id, dimension_id, value, name)
        VALUES (admitted, tenant, p_project, dimension, 'admitted', 'Project administrators');
    END IF;
    -- Applied by an ordinary rule_apply job, queued by the offboarding worker.
    INSERT INTO public.access_rules(tenant_id, project_id, kind, name, definition, managed_for)
    VALUES (tenant, p_project, 'grant', 'Former members: project administrators',
            jsonb_build_object('kind', 'grant',
                'selector', jsonb_build_object('source', 'capability',
                                               'required_capability', 'project.member.manage'),
                'scopes', jsonb_build_array(jsonb_build_object(
                    'dimension_id', dimension,
                    'values', jsonb_build_object('source', 'constant',
                                                 'values', jsonb_build_array('admitted')))),
                'clearances', '[]'::jsonb),
            'library:former_members')
    ON CONFLICT (project_id, managed_for) DO NOTHING;
    root := lodge_private.project_root_folder(p_project);
    INSERT INTO public.asset_folders
        (tenant_id, project_id, parent_id, name, kind, scope_requirements)
    VALUES (tenant, p_project, root, 'Former members', 'former_members',
            jsonb_build_array(jsonb_build_object(
                'dimension_id', dimension, 'acceptable_keys', jsonb_build_array(admitted))))
    RETURNING id INTO folder;
    own_tuple := lodge_private.folder_tuple(p_project, folder);
    UPDATE public.asset_folders SET own_access_tuple_id = own_tuple WHERE id = folder;
    PERFORM lodge_private.add_folder_content(p_project, root, own_tuple);
    RETURN folder;
END
$fn$;

-- Move a departed person's My files into "Former members / <name>". Their
-- private sharing is withdrawn, so the folder's administrator requirement
-- governs every item. System work only.
CREATE FUNCTION public.lodge_library_offboard_member(p_project uuid, p_user uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    personal uuid;
    container uuid;
    root uuid;
    label text;
BEGIN
    IF NOT lodge_private.library_system_session() THEN
        RAISE EXCEPTION 'Offboarding runs as system work' USING ERRCODE = '42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT id INTO personal FROM public.asset_folders
    WHERE project_id = p_project AND kind = 'personal' AND owner_user_id = p_user FOR UPDATE;
    IF personal IS NULL THEN
        RETURN NULL;
    END IF;
    root := lodge_private.project_root_folder(p_project);
    container := lodge_private.former_members_folder(p_project);
    SELECT left(coalesce(nullif(btrim(display_name), ''), email), 255) INTO label
    FROM public.users WHERE id = p_user;
    PERFORM lodge_private.lock_folders(ARRAY[root, container, personal]);
    UPDATE public.asset_folders
    SET kind = 'former_member', former_owner_id = p_user, owner_user_id = NULL,
        parent_id = container, name = coalesce(label, 'Former member'), updated_at = now()
    WHERE id = personal;
    PERFORM lodge_private.recompute_subtree(p_project, personal);
    PERFORM lodge_private.mark_folder_dirty(p_project, root);
    PERFORM lodge_private.add_folder_content(
        p_project, container, (SELECT access_tuple_id FROM public.asset_folders WHERE id = personal)
    );
    RETURN personal;
END
$fn$;

-- Restore puts items whose folder is still in the trash back at the root.
-- Items from someone's My files go back to that My files instead, so restoring
-- never opens a private item to the project.
CREATE OR REPLACE FUNCTION public.lodge_library_restore(p_project uuid, p_trash uuid[])
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $fn$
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
    home uuid;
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
                -- A folder from someone's My files goes back to that My files.
                home := CASE WHEN folder.owner_user_id IS NULL THEN root_id
                    ELSE lodge_private.personal_folder(p_project, folder.owner_user_id) END;
                UPDATE public.asset_folders
                SET parent_id = home,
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
        -- Items from a trashed folder in someone's My files return to that My files.
        FOR stray IN
            SELECT p.asset_kind, p.logical_asset_id, f.owner_user_id
            FROM public.asset_folder_placements p
            JOIN public.asset_folders f ON f.id = p.folder_id
            WHERE p.project_id = p_project AND f.trashed_at IS NOT NULL AND p.trashed_at IS NULL
        LOOP
            home := CASE WHEN stray.owner_user_id IS NULL THEN root_id
                ELSE lodge_private.personal_folder(p_project, stray.owner_user_id) END;
            changes := changes || lodge_private.reroot_placement(
                p_project, stray.asset_kind, stray.logical_asset_id, home
            );
            PERFORM lodge_private.mark_folder_dirty(p_project, home);
        END LOOP;
        UPDATE public.asset_shortcuts s
        SET folder_id = CASE WHEN f.owner_user_id IS NULL THEN root_id
            ELSE lodge_private.personal_folder(p_project, f.owner_user_id) END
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

-- Losing a person or their project access queues offboarding for every project
-- where they have My files. The worker re-checks access before moving anything.
-- The access_work kind and the pending-offboard unique index are created by
-- the migration before this file runs (online, see 0749_library_my_files.py).

CREATE FUNCTION lodge_private.enqueue_offboarding(p_user uuid, p_projects uuid[]) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO public.access_work(tenant_id, project_id, kind, payload)
    SELECT f.tenant_id, f.project_id, 'library_offboard',
           jsonb_build_object('user_id', p_user::text)
    FROM public.asset_folders f
    WHERE f.kind = 'personal' AND f.owner_user_id = p_user
      AND (p_projects IS NULL OR f.project_id = ANY (p_projects))
    ON CONFLICT (project_id, (payload->>'user_id'))
        WHERE kind = 'library_offboard' AND status = 'queued' DO NOTHING
$fn$;

CREATE FUNCTION lodge_private.offboard_on_user_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.enqueue_offboarding(OLD.id, NULL);
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_offboard_deactivated AFTER UPDATE OF is_active ON public.users
FOR EACH ROW WHEN (OLD.is_active AND NOT NEW.is_active)
EXECUTE FUNCTION lodge_private.offboard_on_user_change();
CREATE TRIGGER lodge_offboard_deleted AFTER DELETE ON public.users
FOR EACH ROW EXECUTE FUNCTION lodge_private.offboard_on_user_change();

CREATE FUNCTION lodge_private.offboard_on_membership_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_TABLE_NAME = 'project_members' THEN
        PERFORM lodge_private.enqueue_offboarding(OLD.user_id, ARRAY[OLD.project_id]);
    ELSIF TG_TABLE_NAME = 'group_members' THEN
        PERFORM lodge_private.enqueue_offboarding(OLD.user_id, ARRAY(
            SELECT g.project_id FROM public.project_group_members g WHERE g.group_id = OLD.group_id));
    ELSE
        PERFORM lodge_private.enqueue_offboarding(m.user_id, ARRAY[OLD.project_id])
        FROM public.group_members m WHERE m.group_id = OLD.group_id;
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_offboard_member_removed AFTER DELETE ON public.project_members
FOR EACH ROW EXECUTE FUNCTION lodge_private.offboard_on_membership_change();
CREATE TRIGGER lodge_offboard_group_member_removed AFTER DELETE ON public.group_members
FOR EACH ROW EXECUTE FUNCTION lodge_private.offboard_on_membership_change();
CREATE TRIGGER lodge_offboard_group_removed AFTER DELETE ON public.project_group_members
FOR EACH ROW EXECUTE FUNCTION lodge_private.offboard_on_membership_change();

CREATE OR REPLACE FUNCTION public.lodge_authorize_library_call(p_payload text, p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE receipt jsonb := lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:library-operation');
BEGIN
    IF receipt->>'operation' NOT IN (
        'library.root','library.folder.create','library.folder.rename','library.paths.create',
        'library.shortcut.create','library.shortcut.rename','library.move','library.folder.access',
        'library.access.names','library.access.vocabulary','library.item.access','library.trash',
        'library.restore','library.delete','library.transfer.create','library.transfer.cancel',
        'library.transfer.dispatch_failed','library.transfer.record','library.transfer.read',
        'library.transfer.dependency','library.personal'
    ) OR jsonb_array_length(receipt->'targets') IS DISTINCT FROM 1
      OR (receipt->'targets'->>0) !~ '^args:[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Library operation is not authorized' USING ERRCODE='42501';
    END IF;
    PERFORM lodge_private.register_access_authorization(receipt,receipt->>'principal_kind');
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.library_make_private(uuid, text, uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.library_leave_personal(uuid, text, uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.personal_folder(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.library_destination_owner() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_personal_folder(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_shared_with_me(uuid, integer, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_item_owner(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.former_members_folder(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.lodge_library_offboard_member(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.enqueue_offboarding(uuid, uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.offboard_on_user_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.offboard_on_membership_change() FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
    GRANT EXECUTE ON FUNCTION public.lodge_library_personal_folder(uuid),
        public.lodge_library_shared_with_me(uuid, integer, integer),
        public.lodge_library_item_owner(uuid, text, uuid) TO lodge_app;
END IF; END $grant$;
