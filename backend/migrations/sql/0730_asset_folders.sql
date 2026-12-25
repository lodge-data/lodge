-- Folder tree and placements. Writes go through the library functions in 0732,
-- which are SECURITY DEFINER and validate their arguments; the request role is
-- refused direct inserts, updates and deletes by the policies below.

CREATE TABLE asset_folders (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    parent_id uuid REFERENCES asset_folders(id),
    name text NOT NULL CHECK (
        length(btrim(name)) > 0 AND length(name) <= 255 AND name !~ '[[:cntrl:]]'
    ),
    -- Case-folded name for ordering. A stored column keeps the name indexes on
    -- plain text, so the tenant policy can police reads as well as writes.
    name_key text GENERATED ALWAYS AS (lower(name)) STORED,
    -- What an administrator set on this folder. The effective requirement of a
    -- folder is derived from these along its path to the root.
    scope_requirements jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(scope_requirements) = 'array'),
    markings uuid[] NOT NULL DEFAULT '{}' CHECK (array_position(markings, NULL) IS NULL),
    -- The effective requirement of everything placed directly in this folder.
    own_access_tuple_id uuid REFERENCES access_tuples(id)
        ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    -- A requirement this folder keeps whatever its path becomes: a copy keeps its
    -- source's, and a folder restored out of a trashed parent keeps the one it
    -- had there. Every descendant carries it.
    retained_access_tuple_id uuid REFERENCES access_tuples(id),
    access_tuple_id uuid REFERENCES access_tuples(id)
        ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    -- True when something an everyone-can-see asset sits below this folder.
    has_open_content boolean NOT NULL DEFAULT false,
    trashed_at timestamptz,
    trashed_by uuid,
    trash_id uuid,
    trash_root boolean NOT NULL DEFAULT false,
    purged_at timestamptz,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((trashed_at IS NULL) = (trash_id IS NULL)),
    CHECK (NOT trash_root OR trashed_at IS NOT NULL),
    CHECK (purged_at IS NULL OR trashed_at IS NOT NULL)
);
CREATE UNIQUE INDEX uq_asset_folders_root ON asset_folders(project_id) WHERE parent_id IS NULL;
CREATE INDEX ix_asset_folders_children ON asset_folders(parent_id, name_key, id)
    WHERE parent_id IS NOT NULL;
CREATE INDEX ix_asset_folders_project ON asset_folders(project_id, name_key);
CREATE INDEX ix_asset_folders_trash ON asset_folders(project_id, trashed_at) WHERE trash_root;
CREATE INDEX ix_asset_folders_trash_batch ON asset_folders(trash_id) WHERE trash_id IS NOT NULL;
CREATE INDEX ix_asset_folders_tuple ON asset_folders(access_tuple_id)
    WHERE access_tuple_id IS NOT NULL;

CREATE FUNCTION lodge_private.library_asset_table(p_kind text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
    SELECT CASE p_kind
        WHEN 'datatable' THEN 'data_tables'
        WHEN 'model' THEN 'model_assets'
        WHEN 'document' THEN 'documents'
        WHEN 'file' THEN 'files'
        WHEN 'video' THEN 'videos'
        WHEN 'network_mapping' THEN 'network_mappings'
        WHEN 'document_workspace' THEN 'document_workspaces'
        WHEN 'video_workspace' THEN 'video_workspaces'
        WHEN 'network_workspace' THEN 'network_workspaces'
        WHEN 'spreadsheet_workspace' THEN 'spreadsheet_workspaces'
        WHEN 'ontology_workspace' THEN 'ontology_workspaces'
        WHEN 'app_workspace' THEN 'app_workspaces'
        WHEN 'published_dataset' THEN 'published_datasets'
        WHEN 'transform' THEN 'transforms'
        WHEN 'workflow_automation' THEN 'managed_pipeline_definitions'
    END
$fn$;

-- CHECK constraints run as the writer. Expose only this immutable kind test,
-- keeping the table-name resolver and every authority helper private.
CREATE FUNCTION public.lodge_library_placed_kind(p_kind text) RETURNS boolean
LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT lodge_private.library_asset_table(p_kind) IS NOT NULL
$fn$;

CREATE TABLE asset_folder_placements (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    asset_kind text NOT NULL CHECK (lodge_private.library_asset_table(asset_kind) IS NOT NULL),
    logical_asset_id uuid NOT NULL,
    folder_id uuid NOT NULL REFERENCES asset_folders(id),
    -- The asset's effective tuple, mirrored so a placement is hidden from the
    -- people the asset is hidden from.
    access_tuple_id uuid,
    trashed_at timestamptz,
    trashed_by uuid,
    trash_id uuid,
    trash_root boolean NOT NULL DEFAULT false,
    purged_at timestamptz,
    placed_by uuid,
    placed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, asset_kind, logical_asset_id),
    CHECK ((trashed_at IS NULL) = (trash_id IS NULL)),
    CHECK (NOT trash_root OR trashed_at IS NOT NULL),
    CHECK (purged_at IS NULL OR trashed_at IS NOT NULL)
);
CREATE INDEX ix_asset_folder_placements_folder ON asset_folder_placements(folder_id, asset_kind)
    WHERE purged_at IS NULL;
CREATE INDEX ix_asset_folder_placements_tuple ON asset_folder_placements(folder_id, access_tuple_id)
    WHERE purged_at IS NULL AND trashed_at IS NULL;
CREATE INDEX ix_asset_folder_placements_trash ON asset_folder_placements(project_id, trashed_at)
    WHERE trash_root AND purged_at IS NULL;
CREATE INDEX ix_asset_folder_placements_batch ON asset_folder_placements(trash_id)
    WHERE trash_id IS NOT NULL;

-- Distinct tuples of the visible things below each folder, for the folder
-- visibility rule "a person who can see something inside it".
CREATE TABLE asset_folder_content_tuples (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    folder_id uuid NOT NULL REFERENCES asset_folders(id) ON DELETE CASCADE,
    tuple_id uuid NOT NULL REFERENCES access_tuples(id) ON DELETE CASCADE,
    PRIMARY KEY (folder_id, tuple_id)
);
CREATE INDEX ix_asset_folder_content_tuple ON asset_folder_content_tuples(tuple_id);

-- Folders whose content summary must be rebuilt before the transaction commits.
CREATE TABLE asset_folder_content_dirty (
    project_id uuid NOT NULL,
    folder_id uuid NOT NULL,
    PRIMARY KEY (project_id, folder_id)
);
ALTER TABLE asset_folder_content_dirty ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION lodge_private.folder_integrity() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    parent asset_folders%ROWTYPE;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.project_id IS DISTINCT FROM OLD.project_id THEN
        RAISE EXCEPTION 'a folder cannot change project' USING ERRCODE = '23514';
    END IF;
    IF NEW.parent_id IS NULL THEN
        IF TG_OP = 'UPDATE' AND OLD.parent_id IS NOT NULL THEN
            RAISE EXCEPTION 'the project root cannot be recreated' USING ERRCODE = '23514';
        END IF;
    ELSE
        SELECT * INTO parent FROM public.asset_folders WHERE id = NEW.parent_id;
        IF NOT FOUND OR parent.project_id <> NEW.project_id THEN
            RAISE EXCEPTION 'folder parent must be in the same project' USING ERRCODE = '23514';
        END IF;
        IF NEW.tenant_id IS DISTINCT FROM parent.tenant_id THEN
            RAISE EXCEPTION 'folder parent belongs to another tenant' USING ERRCODE = '23514';
        END IF;
        IF TG_OP = 'UPDATE' AND NEW.parent_id IS DISTINCT FROM OLD.parent_id AND EXISTS (
            WITH RECURSIVE ancestors(id, parent_id) AS (
                SELECT f.id, f.parent_id FROM public.asset_folders f WHERE f.id = NEW.parent_id
                UNION ALL
                SELECT f.id, f.parent_id FROM ancestors a JOIN public.asset_folders f ON f.id = a.parent_id
            ) SELECT 1 FROM ancestors WHERE id = NEW.id
        ) THEN
            RAISE EXCEPTION 'a folder cannot move into itself' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_folder_integrity BEFORE INSERT OR UPDATE OF parent_id, project_id, tenant_id
ON asset_folders FOR EACH ROW EXECUTE FUNCTION lodge_private.folder_integrity();
CREATE TRIGGER lodge_record_access BEFORE INSERT OR UPDATE OF
    own_access_tuple_id, access_tuple_id, tenant_id, project_id
ON asset_folders FOR EACH ROW EXECUTE FUNCTION lodge_record_access_guard();

-- Record-level visibility. The tenant isolation policy is installed by the
-- migration; these add the access test and refuse direct writes.
CREATE POLICY lodge_folder_access ON asset_folders AS RESTRICTIVE FOR SELECT USING (
    (SELECT public.lodge_has_access_principal()) AND (
        access_tuple_id IS NULL OR has_open_content
        OR access_tuple_id = ANY (ARRAY(SELECT tuple_id FROM public.principal_visible_tuples))
        OR id = ANY (ARRAY(
            SELECT c.folder_id FROM public.asset_folder_content_tuples c
            WHERE c.tuple_id = ANY (ARRAY(SELECT tuple_id FROM public.principal_visible_tuples))
        ))
    )
);
CREATE POLICY lodge_folder_placement_access ON asset_folder_placements AS RESTRICTIVE
FOR SELECT USING (
    (SELECT public.lodge_has_access_principal()) AND (
        access_tuple_id IS NULL
        OR access_tuple_id = ANY (ARRAY(SELECT tuple_id FROM public.principal_visible_tuples))
    )
);
CREATE POLICY lodge_folder_content_access ON asset_folder_content_tuples AS RESTRICTIVE
FOR SELECT USING ((SELECT public.lodge_has_access_principal()));

DO $policies$
DECLARE
    relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'asset_folders', 'asset_folder_placements', 'asset_folder_content_tuples'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format(
            'CREATE POLICY lodge_library_no_insert ON public.%I AS RESTRICTIVE '
            'FOR INSERT WITH CHECK (false)', relation
        );
        EXECUTE format(
            'CREATE POLICY lodge_library_no_update ON public.%I AS RESTRICTIVE '
            'FOR UPDATE USING (false) WITH CHECK (false)', relation
        );
        EXECUTE format(
            'CREATE POLICY lodge_library_no_delete ON public.%I AS RESTRICTIVE '
            'FOR DELETE USING (false)', relation
        );
    END LOOP;
END
$policies$;

CREATE FUNCTION lodge_private.library_system_session() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE'), false)
    FROM pg_roles r JOIN pg_class c ON c.oid = 'public.asset_folders'::regclass
    WHERE r.rolname = CASE WHEN current_setting('role', true) IN ('', 'none')
        THEN session_user ELSE current_setting('role', true) END
$fn$;

-- This receiver accepts only Library assertions. The shared registrar binds
-- the active human or service account, project, tenant, expiry and transaction.
CREATE FUNCTION lodge_authorize_library_call(p_payload text, p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    receipt jsonb := lodge_private.verify_auth_assertion(
        p_payload, p_signature, 'lodge-db:library-operation'
    );
BEGIN
    IF receipt->>'operation' NOT IN (
        'library.root', 'library.folder.create', 'library.folder.rename',
        'library.paths.create', 'library.shortcut.create', 'library.shortcut.rename',
        'library.move', 'library.folder.access', 'library.access.names',
        'library.access.vocabulary', 'library.item.access', 'library.trash',
        'library.restore', 'library.delete'
    ) OR jsonb_array_length(receipt->'targets') IS DISTINCT FROM 1
      OR (receipt->'targets'->>0) !~ '^args:[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Library operation is not authorized' USING ERRCODE = '42501';
    END IF;
    PERFORM lodge_private.register_access_authorization(receipt, receipt->>'principal_kind');
END
$fn$;
REVOKE ALL ON FUNCTION lodge_authorize_library_call(text, text) FROM PUBLIC;

-- A request needs a signed, transaction-local authorization for the exact
-- operation inputs. Tenant or principal settings alone authorize no mutation.
CREATE FUNCTION lodge_private.assert_library_caller(
    p_project uuid, p_operation text, p_arguments jsonb
) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    project_tenant uuid;
    caller text := NULLIF(current_setting('lodge.tenant_id', true), '');
    target text;
BEGIN
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'project not found' USING ERRCODE = '42704';
    END IF;
    IF caller IS NOT NULL AND project_tenant IS NOT NULL AND project_tenant::text <> caller THEN
        RAISE EXCEPTION 'project not found' USING ERRCODE = '42704';
    END IF;
    IF lodge_private.library_system_session() THEN
        RETURN project_tenant;
    END IF;
    target := 'args:' || encode(public.digest(convert_to(p_arguments::text, 'UTF8'), 'sha256'), 'hex');
    IF p_operation IS NULL
       OR p_arguments IS NULL OR NOT coalesce(
           public.lodge_access_admin_write_allowed(p_project, p_operation, target), false
       ) THEN
        RAISE EXCEPTION 'Library operation is not authorized' USING ERRCODE = '42501';
    END IF;
    RETURN project_tenant;
END
$fn$;

CREATE FUNCTION lodge_private.library_actor() RETURNS uuid
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp AS $fn$
    SELECT CASE WHEN current_setting('lodge.principal_kind', true) = 'user'
        AND current_setting('lodge.principal_id', true) ~* '^[0-9a-f-]{36}$'
        THEN current_setting('lodge.principal_id', true)::uuid END
$fn$;

-- The folder every project has at its top. Created on first use.
CREATE FUNCTION lodge_private.project_root_folder(p_project uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    root_id uuid;
BEGIN
    SELECT id INTO root_id FROM public.asset_folders
    WHERE project_id = p_project AND parent_id IS NULL;
    IF root_id IS NOT NULL THEN
        RETURN root_id;
    END IF;
    INSERT INTO public.asset_folders (tenant_id, project_id, parent_id, name)
    SELECT p.tenant_id, p.id, NULL, 'Library' FROM public.projects p WHERE p.id = p_project
    ON CONFLICT (project_id) WHERE parent_id IS NULL DO NOTHING
    RETURNING id INTO root_id;
    IF root_id IS NULL THEN
        SELECT id INTO STRICT root_id FROM public.asset_folders
        WHERE project_id = p_project AND parent_id IS NULL;
    END IF;
    RETURN root_id;
END
$fn$;

-- Markings accumulate down the tree. For scope, the nearest folder that names a
-- dimension decides that dimension, so a department folder inside a site folder
-- is limited to both the site and the department.
CREATE FUNCTION lodge_private.folder_effective(p_folder uuid)
RETURNS TABLE (scopes jsonb, markings uuid[])
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    WITH RECURSIVE chain(id, parent_id, depth, scope_requirements, markings) AS (
        SELECT f.id, f.parent_id, 0, f.scope_requirements, f.markings
        FROM public.asset_folders f WHERE f.id = p_folder
        UNION ALL
        SELECT f.id, f.parent_id, c.depth + 1, f.scope_requirements, f.markings
        FROM chain c JOIN public.asset_folders f ON f.id = c.parent_id
    ), clauses AS (
        SELECT DISTINCT ON (r.value->>'dimension_id') r.value AS clause
        FROM chain c CROSS JOIN LATERAL jsonb_array_elements(c.scope_requirements) r(value)
        ORDER BY r.value->>'dimension_id', c.depth
    )
    SELECT coalesce((SELECT jsonb_agg(clause) FROM clauses), '[]'::jsonb),
           ARRAY(SELECT DISTINCT m FROM chain c CROSS JOIN LATERAL unnest(c.markings) m ORDER BY m)
$fn$;

-- The folder's effective requirement combined with every retained requirement
-- on its path, so a retained requirement survives later declassification.
CREATE FUNCTION lodge_private.folder_tuple(p_project uuid, p_folder uuid) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    WITH RECURSIVE ancestors AS (
        SELECT id, parent_id, retained_access_tuple_id FROM public.asset_folders WHERE id = p_folder
        UNION ALL
        SELECT f.id, f.parent_id, f.retained_access_tuple_id FROM public.asset_folders f
        JOIN ancestors a ON f.id = a.parent_id
    ), requirements AS (
        SELECT public.lodge_intern_access_tuple(p_project, e.scopes, e.markings) AS tuple_id
        FROM lodge_private.folder_effective(p_folder) e
        UNION ALL SELECT retained_access_tuple_id FROM ancestors
    )
    SELECT public.lodge_combine_access_tuples(p_project, array_agg(tuple_id)) FROM requirements
$fn$;

REVOKE ALL ON FUNCTION lodge_private.folder_effective(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.folder_tuple(uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.project_root_folder(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.assert_library_caller(uuid, text, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.library_system_session() FROM PUBLIC;

-- Per-person state. These carry no access tuple of their own: a star or a recent
-- entry only matters when the item it names is visible. Stars on assets are the
-- existing per-user bookmarks, so this table stars folders and shortcuts only.
CREATE TABLE library_stars (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_type text NOT NULL CHECK (item_type IN ('folder', 'shortcut')),
    item_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, user_id, item_type, item_id)
);
CREATE INDEX ix_library_stars_user ON library_stars(project_id, user_id, created_at DESC);

CREATE TABLE library_recents (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_type text NOT NULL CHECK (
        item_type IN ('folder', 'shortcut') OR public.lodge_library_placed_kind(item_type)
    ),
    item_id uuid NOT NULL,
    opened_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, user_id, item_type, item_id)
);
CREATE INDEX ix_library_recents_user ON library_recents(project_id, user_id, opened_at DESC);

-- A pointer to another item, shown in a folder. It reveals nothing the target
-- does not: the mirrored tuple hides it from whoever cannot see the target.
CREATE TABLE asset_shortcuts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    folder_id uuid NOT NULL REFERENCES asset_folders(id),
    target_kind text NOT NULL CHECK (
        target_kind = 'folder' OR lodge_private.library_asset_table(target_kind) IS NOT NULL
    ),
    target_id uuid NOT NULL,
    name_override text CHECK (
        name_override IS NULL OR (
            length(btrim(name_override)) > 0 AND length(name_override) <= 255
            AND name_override !~ '[[:cntrl:]]'
        )
    ),
    access_tuple_id uuid,
    trashed_at timestamptz,
    trash_id uuid,
    trash_root boolean NOT NULL DEFAULT false,
    created_by uuid REFERENCES users(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((trashed_at IS NULL) = (trash_id IS NULL)),
    CHECK (NOT trash_root OR trashed_at IS NOT NULL)
);
CREATE INDEX ix_asset_shortcuts_folder ON asset_shortcuts(folder_id) WHERE trashed_at IS NULL;
CREATE INDEX ix_asset_shortcuts_target ON asset_shortcuts(project_id, target_kind, target_id);
CREATE INDEX ix_asset_shortcuts_trash ON asset_shortcuts(project_id, trashed_at) WHERE trash_root;
CREATE POLICY lodge_shortcut_access ON asset_shortcuts AS RESTRICTIVE FOR SELECT USING (
    (SELECT public.lodge_has_access_principal()) AND (
        access_tuple_id IS NULL
        OR access_tuple_id = ANY (ARRAY(SELECT tuple_id FROM public.principal_visible_tuples))
    )
);
ALTER TABLE asset_shortcuts ENABLE ROW LEVEL SECURITY;
CREATE POLICY lodge_library_no_insert ON asset_shortcuts AS RESTRICTIVE
    FOR INSERT WITH CHECK (false);
CREATE POLICY lodge_library_no_update ON asset_shortcuts AS RESTRICTIVE
    FOR UPDATE USING (false) WITH CHECK (false);
CREATE POLICY lodge_library_no_delete ON asset_shortcuts AS RESTRICTIVE
    FOR DELETE USING (false);
