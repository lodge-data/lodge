-- One row per (target, source). The effective requirement of a target is the
-- combination of every contribution, so a folder, a rule, a lineage edge and a
-- steward can each own their part and withdraw it without disturbing the rest.
-- target_id is the logical asset id: branch copies follow it.
CREATE TABLE access_requirement_contributions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    target_kind text NOT NULL CHECK (lodge_private.access_asset_table(target_kind) IS NOT NULL),
    target_id uuid NOT NULL,
    -- This relation stores whole-asset requirements.
    property_name text CHECK (property_name IS NULL),
    source_kind text NOT NULL CHECK (
        source_kind IN ('rule', 'folder', 'direct', 'lineage', 'relationship', 'history')
    ),
    source_id uuid NOT NULL,
    tuple_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tuple_id, project_id) REFERENCES access_tuples(id, project_id)
        ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    UNIQUE NULLS NOT DISTINCT (
        project_id, target_kind, target_id, property_name, source_kind, source_id
    )
);
CREATE INDEX ix_access_contributions_source
    ON access_requirement_contributions(project_id, source_kind, source_id);
ALTER TABLE access_requirement_contributions ENABLE ROW LEVEL SECURITY;
CREATE POLICY lodge_access_no_insert ON access_requirement_contributions AS RESTRICTIVE
    FOR INSERT WITH CHECK (false);
CREATE POLICY lodge_access_no_update ON access_requirement_contributions AS RESTRICTIVE
    FOR UPDATE USING (false) WITH CHECK (false);
CREATE POLICY lodge_access_no_delete ON access_requirement_contributions AS RESTRICTIVE
    FOR DELETE USING (false);
CREATE POLICY lodge_access_private ON access_requirement_contributions AS RESTRICTIVE
    FOR SELECT USING (false);
CREATE POLICY lodge_tenant_isolation ON access_requirement_contributions AS PERMISSIVE FOR ALL USING ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL)))) WITH CHECK ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL))));

-- Preserve classifications written before contributions existed. The import is
-- a direct source, independent of subsequent folder/rule changes. Lock each
-- source against writes before reading any of them, including logical families
-- whose physical records have been deleted and may be restored.
DO $import$
DECLARE
    kind text;
    kinds text[] := ARRAY[
        'entity', 'relationship', 'connector', 'datatable', 'model', 'document',
        'web_corpus', 'file', 'video', 'tabular_ontology_mapping', 'network_graph_projection',
        'document_workspace', 'video_workspace', 'network_mapping', 'conversation',
        'ontology_operation', 'network_workspace', 'spreadsheet_workspace', 'ontology_workspace',
        'app_workspace', 'published_dataset', 'transform', 'workflow_automation'
    ];
BEGIN
    LOCK TABLE access_tuples IN SHARE MODE;
    IF NOT EXISTS (SELECT 1 FROM access_tuples) THEN
        RETURN;
    END IF;
    FOREACH kind IN ARRAY kinds LOOP
        EXECUTE format('LOCK TABLE public.%I IN SHARE MODE', lodge_private.access_asset_table(kind));
    END LOOP;
    LOCK TABLE lodge_private.logical_asset_access IN SHARE MODE;
    FOREACH kind IN ARRAY kinds LOOP
        EXECUTE format($sql$
            INSERT INTO access_requirement_contributions
                (tenant_id, project_id, target_kind, target_id, source_kind, source_id, tuple_id)
            SELECT p.tenant_id, r.project_id, $1, r.target_id, 'direct', r.target_id,
                lodge_combine_access_tuples(r.project_id, array_agg(r.requirement))
            FROM (
                SELECT physical.project_id, coalesce(i.logical_asset_id, physical.id) AS target_id,
                    physical.own_access_tuple_id AS requirement
                FROM public.%I physical
                LEFT JOIN lodge_private.asset_access_instances i
                    ON i.project_id = physical.project_id AND i.asset_kind = $1
                    AND i.asset_id = physical.id
                WHERE physical.own_access_tuple_id IS NOT NULL
                UNION ALL
                SELECT project_id, logical_asset_id, own_access_tuple_id
                FROM lodge_private.logical_asset_access
                WHERE asset_kind = $1 AND own_access_tuple_id IS NOT NULL
            ) r JOIN projects p ON p.id = r.project_id
            GROUP BY p.tenant_id, r.project_id, r.target_id
        $sql$, lodge_private.access_asset_table(kind)) USING kind;
    END LOOP;
END
$import$;

-- Resolve the logical asset a physical id belongs to. Ordinary records have no
-- copy metadata and are their own logical asset.
CREATE FUNCTION lodge_private.logical_access_target(p_project uuid, p_kind text, p_target uuid)
RETURNS uuid LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(
        lodge_private.register_logical_asset_access(p_project, p_kind, p_target), p_target
    )
$fn$;

-- Write the combination of a target's contributions to the target. Copied
-- assets update the logical record, whose trigger reaches every instance.
CREATE FUNCTION lodge_recompute_access_requirement(p_project uuid, p_kind text, p_target uuid)
RETURNS uuid LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    logical_id uuid := lodge_private.logical_access_target(p_project, p_kind, p_target);
    target_table text := lodge_private.access_asset_table(p_kind);
    requirement uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_kind || ':' || logical_id::text, 1964));
    SELECT lodge_combine_access_tuples(p_project, array_agg(c.tuple_id)) INTO requirement
    FROM access_requirement_contributions c
    WHERE c.project_id = p_project AND c.target_kind = p_kind
        AND c.target_id = logical_id AND c.property_name IS NULL;
    IF EXISTS (
        SELECT 1 FROM lodge_private.logical_asset_access
        WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = logical_id
    ) THEN
        UPDATE lodge_private.logical_asset_access SET own_access_tuple_id = requirement
        WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = logical_id
            AND own_access_tuple_id IS DISTINCT FROM requirement;
    ELSE
        EXECUTE format(
            'UPDATE public.%I SET own_access_tuple_id = $1 WHERE id = $2 AND project_id = $3 '
            'AND own_access_tuple_id IS DISTINCT FROM $1', target_table
        ) USING requirement, logical_id, p_project;
    END IF;
    RETURN requirement;
END
$fn$;

-- Replace everything one source contributes, in one transaction. p_items is an
-- array of {target_kind, target_id, tuple_id}; an empty array withdraws the
-- source. Every target the source touched before or touches now is recomputed.
-- Returns the number of targets recomputed.
CREATE FUNCTION lodge_replace_access_contributions(
    p_project uuid, p_source_kind text, p_source_id uuid, p_items jsonb
) RETURNS integer LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    item record;
    target record;
    touched integer := 0;
    kinds text[];
    ids uuid[];
BEGIN
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' THEN
        RAISE EXCEPTION 'access contributions must be an array' USING ERRCODE = '23514';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT coalesce(array_agg(c.target_kind), '{}'), coalesce(array_agg(c.target_id), '{}')
    INTO kinds, ids FROM access_requirement_contributions c
    WHERE c.project_id = p_project AND c.source_kind = p_source_kind AND c.source_id = p_source_id;
    DELETE FROM access_requirement_contributions
    WHERE project_id = p_project AND source_kind = p_source_kind AND source_id = p_source_id;
    FOR item IN
        SELECT i.target_kind, i.target_id, i.tuple_id
        FROM jsonb_to_recordset(p_items) AS i(target_kind text, target_id uuid, tuple_id uuid)
    LOOP
        IF item.target_kind IS NULL OR item.target_id IS NULL OR item.tuple_id IS NULL THEN
            RAISE EXCEPTION 'malformed access contribution' USING ERRCODE = '23514';
        END IF;
        INSERT INTO access_requirement_contributions
            (tenant_id, project_id, target_kind, target_id, source_kind, source_id, tuple_id)
        SELECT p.tenant_id, p_project, item.target_kind,
            lodge_private.logical_access_target(p_project, item.target_kind, item.target_id),
            p_source_kind, p_source_id, item.tuple_id
        FROM projects p WHERE p.id = p_project
        ON CONFLICT (project_id, target_kind, target_id, property_name, source_kind, source_id)
        DO UPDATE SET tuple_id = lodge_combine_access_tuples(
            p_project, ARRAY[access_requirement_contributions.tuple_id, EXCLUDED.tuple_id]
        );
        kinds := kinds || item.target_kind;
        ids := ids || lodge_private.logical_access_target(p_project, item.target_kind, item.target_id);
    END LOOP;
    FOR target IN
        SELECT DISTINCT t.kind AS target_kind, t.id AS target_id FROM unnest(kinds, ids) AS t(kind, id)
        ORDER BY 1, 2
    LOOP
        PERFORM lodge_recompute_access_requirement(p_project, target.target_kind, target.target_id);
        touched := touched + 1;
    END LOOP;
    RETURN touched;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.logical_access_target(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_recompute_access_requirement(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_replace_access_contributions(uuid, text, uuid, jsonb) FROM PUBLIC;

-- Restore admission checks remain identical to 0689. Captured requirements
-- have their own source so later folder/rule recomputation cannot erase them.
CREATE OR REPLACE FUNCTION public.lodge_inherit_history_access(
    p_kind text, p_asset uuid, p_version uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    saved record;
    target record;
    target_table text := lodge_private.access_asset_table(p_kind);
BEGIN
    SELECT id, asset_kind, asset_id, project_id, tenant_id, access_tuple_id,
        access_parent_resolved INTO saved FROM public.asset_versions WHERE id = p_version;
    IF NOT FOUND OR saved.asset_kind IS DISTINCT FROM p_kind OR target_table IS NULL THEN
        RAISE EXCEPTION 'history inheritance source is unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO target FROM lodge_private.history_source_state(p_kind, p_asset);
    IF NOT FOUND OR target.project_id IS DISTINCT FROM saved.project_id OR (
        p_asset <> saved.asset_id AND NOT EXISTS (
            SELECT 1 FROM lodge_private.asset_access_instances a
            JOIN lodge_private.asset_access_instances b ON b.project_id = a.project_id
                AND b.asset_kind = a.asset_kind AND b.logical_asset_id = a.logical_asset_id
            WHERE a.project_id = saved.project_id AND a.asset_kind = p_kind
                AND a.asset_id = saved.asset_id AND b.asset_id = p_asset
        )
    ) THEN
        RAISE EXCEPTION 'history inheritance source is unavailable' USING ERRCODE = '42501';
    END IF;
    IF saved.access_parent_resolved IS NOT TRUE
        OR NOT lodge_private.history_caller_can_read(saved.project_id, saved.tenant_id, saved.access_tuple_id)
        OR NOT lodge_private.history_caller_can_read(target.project_id, target.tenant_id, target.requirement) THEN
        RAISE EXCEPTION 'history inheritance source is unavailable' USING ERRCODE = '42501';
    END IF;
    IF saved.access_tuple_id IS NULL THEN
        RETURN;
    END IF;
    PERFORM public.lodge_replace_access_contributions(
        saved.project_id, 'history', saved.id,
        jsonb_build_array(jsonb_build_object(
            'target_kind', p_kind, 'target_id', p_asset, 'tuple_id', saved.access_tuple_id
        ))
    );
END
$fn$;
