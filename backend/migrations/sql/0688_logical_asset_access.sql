CREATE TABLE lodge_private.logical_asset_access (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    asset_kind text NOT NULL,
    logical_asset_id uuid NOT NULL,
    own_access_tuple_id uuid REFERENCES public.access_tuples(id)
        ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    PRIMARY KEY (project_id, asset_kind, logical_asset_id)
);

CREATE TABLE lodge_private.asset_access_instances (
    project_id uuid NOT NULL,
    asset_kind text NOT NULL,
    asset_id uuid NOT NULL,
    logical_asset_id uuid NOT NULL,
    PRIMARY KEY (project_id, asset_kind, asset_id),
    FOREIGN KEY (project_id, asset_kind, logical_asset_id)
        REFERENCES lodge_private.logical_asset_access(project_id, asset_kind, logical_asset_id)
        ON DELETE CASCADE
);
CREATE INDEX ix_asset_access_instances_logical ON lodge_private.asset_access_instances
    (project_id, asset_kind, logical_asset_id);
ALTER TABLE lodge_private.logical_asset_access ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.asset_access_instances ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION lodge_private.access_asset_table(p_kind text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
    SELECT CASE p_kind
        WHEN 'entity' THEN 'entities'
        WHEN 'relationship' THEN 'entity_relationships'
        WHEN 'connector' THEN 'connector_configs'
        WHEN 'datatable' THEN 'data_tables'
        WHEN 'model' THEN 'model_assets'
        WHEN 'document' THEN 'documents'
        WHEN 'web_corpus' THEN 'web_corpora'
        WHEN 'file' THEN 'files'
        WHEN 'video' THEN 'videos'
        WHEN 'tabular_ontology_mapping' THEN 'tabular_ontology_mappings'
        WHEN 'network_graph_projection' THEN 'network_graph_projections'
        WHEN 'document_workspace' THEN 'document_workspaces'
        WHEN 'video_workspace' THEN 'video_workspaces'
        WHEN 'network_mapping' THEN 'network_mappings'
        WHEN 'conversation' THEN 'conversations'
        WHEN 'ontology_operation' THEN 'ontology_operation_runs'
        WHEN 'network_workspace' THEN 'network_workspaces'
        WHEN 'spreadsheet_workspace' THEN 'spreadsheet_workspaces'
        WHEN 'ontology_workspace' THEN 'ontology_workspaces'
        WHEN 'app_workspace' THEN 'app_workspaces'
        WHEN 'published_dataset' THEN 'published_datasets'
        WHEN 'transform' THEN 'transforms'
        WHEN 'workflow_automation' THEN 'managed_pipeline_definitions'
    END
$fn$;

CREATE FUNCTION lodge_private.apply_logical_asset_access(
    p_project uuid, p_kind text, p_logical uuid, p_requirement uuid
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    target_table text := lodge_private.access_asset_table(p_kind);
BEGIN
    IF target_table IS NULL THEN
        RAISE EXCEPTION 'unsupported logical asset kind' USING ERRCODE = '23514';
    END IF;
    EXECUTE format(
        'UPDATE public.%I r SET own_access_tuple_id = $1 '
        'FROM lodge_private.asset_access_instances i '
        'WHERE i.project_id = $2 AND i.asset_kind = $3 AND i.logical_asset_id = $4 '
        'AND r.id = i.asset_id AND r.project_id = $2 '
        'AND r.own_access_tuple_id IS DISTINCT FROM $1', target_table
    ) USING p_requirement, p_project, p_kind, p_logical;
END
$fn$;

CREATE FUNCTION lodge_private.propagate_logical_asset_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.apply_logical_asset_access(
        NEW.project_id, NEW.asset_kind, NEW.logical_asset_id, NEW.own_access_tuple_id
    );
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_propagate_logical_asset_access AFTER UPDATE OF own_access_tuple_id
ON lodge_private.logical_asset_access FOR EACH ROW
WHEN (OLD.own_access_tuple_id IS DISTINCT FROM NEW.own_access_tuple_id)
EXECUTE FUNCTION lodge_private.propagate_logical_asset_access();

CREATE FUNCTION lodge_private.register_logical_asset_access(p_project uuid, p_kind text, p_asset uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    target_table text := lodge_private.access_asset_table(p_kind);
    family_ids uuid[];
    logical_id uuid;
    known_families integer;
    requirement uuid;
BEGIN
    IF p_kind = 'ontology_operation' THEN
        -- Run receipts keep their execution IDs; the branch ledger uses this
        -- same kind for operation type definitions, which are configuration.
        RETURN NULL;
    END IF;
    SELECT logical_asset_id INTO logical_id FROM lodge_private.asset_access_instances
    WHERE project_id = p_project AND asset_kind = p_kind AND asset_id = p_asset;
    IF logical_id IS NOT NULL THEN
        RETURN logical_id;
    END IF;
    WITH RECURSIVE links AS NOT MATERIALIZED (
        SELECT resource_id AS physical_id, logical_resource_id AS logical_id
        FROM public.project_branch_changes
        WHERE project_id = p_project AND resource_kind = p_kind AND resource_id <> logical_resource_id
        UNION ALL
        SELECT asset_id, logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id = p_project AND asset_kind = p_kind AND asset_id <> logical_asset_id
    ), family(asset_id) AS (
        SELECT p_asset
        UNION
        SELECT CASE WHEN link.physical_id = parent.asset_id THEN link.logical_id ELSE link.physical_id END
        FROM family parent JOIN links link
            ON link.physical_id = parent.asset_id OR link.logical_id = parent.asset_id
    )
    SELECT array_agg(asset_id) INTO family_ids FROM family;
    IF cardinality(family_ids) = 1 AND NOT EXISTS (
        SELECT 1 FROM lodge_private.logical_asset_access
        WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = p_asset
    ) THEN
        -- Ordinary records use their existing tuple column. Only copied assets
        -- need a persistent logical family and physical-instance projection.
        RETURN NULL;
    END IF;
    SELECT count(DISTINCT logical_asset_id) INTO known_families
    FROM lodge_private.asset_access_instances
    WHERE project_id = p_project AND asset_kind = p_kind AND asset_id = ANY(family_ids);
    IF known_families > 1 THEN
        RAISE EXCEPTION 'inconsistent logical access family' USING ERRCODE = '23514';
    END IF;
    SELECT logical_asset_id INTO logical_id FROM lodge_private.asset_access_instances
    WHERE project_id = p_project AND asset_kind = p_kind AND asset_id = ANY(family_ids)
    LIMIT 1;
    IF logical_id IS NULL THEN
        SELECT candidate INTO logical_id FROM unnest(family_ids) candidate
        WHERE NOT EXISTS (
            SELECT 1 FROM public.project_branch_changes c WHERE c.project_id = p_project
                AND c.resource_kind = p_kind AND c.resource_id = candidate
                AND c.resource_id <> c.logical_resource_id
        ) ORDER BY candidate LIMIT 1;
    END IF;
    IF logical_id IS NULL OR target_table IS NULL THEN
        RAISE EXCEPTION 'invalid logical access family' USING ERRCODE = '23514';
    END IF;
    EXECUTE format(
        'SELECT public.lodge_combine_access_tuples($1, array_agg(own_access_tuple_id)) '
        'FROM public.%I WHERE project_id = $1 AND id = ANY($2)', target_table
    ) INTO requirement USING p_project, family_ids;
    INSERT INTO lodge_private.logical_asset_access AS existing
        (project_id, asset_kind, logical_asset_id, own_access_tuple_id)
    VALUES (p_project, p_kind, logical_id, requirement)
    ON CONFLICT (project_id, asset_kind, logical_asset_id) DO UPDATE
    SET own_access_tuple_id = public.lodge_combine_access_tuples(
        p_project, ARRAY[existing.own_access_tuple_id, EXCLUDED.own_access_tuple_id]
    ) RETURNING own_access_tuple_id INTO requirement;
    EXECUTE format(
        'INSERT INTO lodge_private.asset_access_instances '
        '(project_id, asset_kind, asset_id, logical_asset_id) '
        'SELECT $1, $2, id, $3 FROM public.%I WHERE project_id = $1 AND id = ANY($4) '
        'ON CONFLICT (project_id, asset_kind, asset_id) DO NOTHING', target_table
    ) USING p_project, p_kind, logical_id, family_ids;
    PERFORM lodge_private.apply_logical_asset_access(p_project, p_kind, logical_id, requirement);
    RETURN logical_id;
END
$fn$;

CREATE FUNCTION lodge_private.preserve_existing_asset_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    requirement uuid;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.project_id IS NOT DISTINCT FROM OLD.project_id
        AND NEW.id = OLD.id THEN
        RETURN NEW;
    END IF;
    SELECT own_access_tuple_id INTO requirement FROM lodge_private.logical_asset_access
    WHERE project_id = NEW.project_id AND asset_kind = TG_ARGV[0] AND logical_asset_id = COALESCE((
        SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id = NEW.project_id AND asset_kind = TG_ARGV[0] AND asset_id = NEW.id
    ), NEW.id);
    IF requirement IS NOT NULL THEN
        NEW.own_access_tuple_id := public.lodge_combine_access_tuples(
            NEW.project_id, ARRAY[NEW.own_access_tuple_id, requirement]
        );
        NEW.access_tuple_id := public.lodge_combine_access_tuples(
            NEW.project_id, ARRAY[NEW.access_tuple_id, requirement]
        );
    END IF;
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_private.sync_logical_asset_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    instance lodge_private.asset_access_instances%ROWTYPE;
    logical_id uuid;
BEGIN
    IF TG_OP = 'INSERT' AND NEW.own_access_tuple_id IS NULL THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.own_access_tuple_id IS NOT DISTINCT FROM OLD.own_access_tuple_id
        AND NEW.project_id IS NOT DISTINCT FROM OLD.project_id AND NEW.id = OLD.id THEN
        RETURN NULL;
    END IF;
    SELECT * INTO instance FROM lodge_private.asset_access_instances
    WHERE project_id = CASE WHEN TG_OP = 'INSERT' THEN NEW.project_id ELSE OLD.project_id END
        AND asset_kind = TG_ARGV[0] AND asset_id = CASE WHEN TG_OP = 'INSERT' THEN NEW.id ELSE OLD.id END;
    IF instance.asset_id IS NOT NULL AND instance.project_id IS DISTINCT FROM NEW.project_id THEN
        instance := NULL;
    END IF;
    IF NEW.project_id IS NULL THEN
        RETURN NULL;
    END IF;
    IF instance.asset_id IS NULL THEN
        logical_id := lodge_private.register_logical_asset_access(NEW.project_id, TG_ARGV[0], NEW.id);
        IF logical_id IS NULL THEN
            RETURN NULL;
        END IF;
        instance.logical_asset_id := logical_id;
    ELSIF instance.asset_id <> NEW.id THEN
        IF EXISTS (
            SELECT 1 FROM lodge_private.asset_access_instances
            WHERE project_id = NEW.project_id AND asset_kind = TG_ARGV[0]
                AND asset_id = NEW.id AND logical_asset_id <> instance.logical_asset_id
        ) THEN
            RAISE EXCEPTION 'asset identity has another logical access family' USING ERRCODE = '23514';
        END IF;
        INSERT INTO lodge_private.asset_access_instances
            (project_id, asset_kind, asset_id, logical_asset_id)
        VALUES (NEW.project_id, TG_ARGV[0], NEW.id, instance.logical_asset_id)
        ON CONFLICT (project_id, asset_kind, asset_id) DO NOTHING;
    END IF;
    UPDATE lodge_private.logical_asset_access SET own_access_tuple_id = NEW.own_access_tuple_id
    WHERE project_id = NEW.project_id AND asset_kind = TG_ARGV[0]
        AND logical_asset_id = instance.logical_asset_id
        AND own_access_tuple_id IS DISTINCT FROM NEW.own_access_tuple_id;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.inherit_branch_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    target_table text := lodge_private.access_asset_table(NEW.resource_kind);
    source record;
    target record;
    logical_id uuid;
    requirement uuid;
BEGIN
    IF target_table IS NULL OR NEW.resource_kind = 'ontology_operation'
        OR NEW.resource_id = NEW.logical_resource_id
        OR NEW.change_type = 'deleted' THEN
        RETURN NULL;
    END IF;
    EXECUTE format(
        'SELECT id, project_id, tenant_id, own_access_tuple_id FROM public.%I WHERE id = $1',
        target_table
    ) INTO source USING NEW.logical_resource_id;
    EXECUTE format(
        'SELECT id, project_id, tenant_id, project_branch_id, own_access_tuple_id '
        'FROM public.%I WHERE id = $1', target_table
    ) INTO target USING NEW.resource_id;
    IF source.id IS NULL OR target.id IS NULL OR source.project_id IS DISTINCT FROM NEW.project_id
        OR target.project_id IS DISTINCT FROM NEW.project_id
        OR source.tenant_id IS DISTINCT FROM target.tenant_id
        OR target.project_branch_id IS DISTINCT FROM NEW.branch_id THEN
        RAISE EXCEPTION 'invalid access inheritance endpoints' USING ERRCODE = '23514';
    END IF;
    logical_id := lodge_private.register_logical_asset_access(NEW.project_id, NEW.resource_kind, source.id);
    IF logical_id IS NULL THEN
        RAISE EXCEPTION 'branch copy has no logical access family' USING ERRCODE = '23514';
    END IF;
    SELECT public.lodge_combine_access_tuples(
        NEW.project_id, ARRAY[own_access_tuple_id, target.own_access_tuple_id]
    ) INTO requirement FROM lodge_private.logical_asset_access
    WHERE project_id = NEW.project_id AND asset_kind = NEW.resource_kind AND logical_asset_id = logical_id
    FOR UPDATE;
    IF EXISTS (
        SELECT 1 FROM lodge_private.asset_access_instances i WHERE i.project_id = NEW.project_id
            AND i.asset_kind = NEW.resource_kind AND i.asset_id = target.id AND i.logical_asset_id <> logical_id
    ) THEN
        RAISE EXCEPTION 'branch copy has another logical access family' USING ERRCODE = '23514';
    END IF;
    INSERT INTO lodge_private.asset_access_instances
        (project_id, asset_kind, asset_id, logical_asset_id)
    VALUES (NEW.project_id, NEW.resource_kind, target.id, logical_id)
    ON CONFLICT (project_id, asset_kind, asset_id) DO NOTHING;
    UPDATE lodge_private.logical_asset_access SET own_access_tuple_id = requirement
    WHERE project_id = NEW.project_id AND asset_kind = NEW.resource_kind
        AND logical_asset_id = logical_id AND own_access_tuple_id IS DISTINCT FROM requirement;
    EXECUTE format(
        'UPDATE public.%I SET own_access_tuple_id = $1 WHERE id = $2 '
        'AND own_access_tuple_id IS DISTINCT FROM $1', target_table
    ) USING requirement, target.id;
    RETURN NULL;
END
$fn$;

REVOKE ALL ON ALL TABLES IN SCHEMA lodge_private FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
