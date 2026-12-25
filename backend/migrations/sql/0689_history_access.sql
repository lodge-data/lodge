CREATE TABLE IF NOT EXISTS lodge_private.history_access_sources (
    project_id uuid REFERENCES public.projects(id) ON DELETE CASCADE,
    asset_kind text NOT NULL,
    asset_id uuid NOT NULL,
    UNIQUE NULLS NOT DISTINCT (project_id, asset_kind, asset_id)
);
CREATE INDEX IF NOT EXISTS ix_history_access_sources_asset
ON lodge_private.history_access_sources(asset_kind, asset_id);
ALTER TABLE lodge_private.history_access_sources ENABLE ROW LEVEL SECURITY;

CREATE OR REPLACE FUNCTION public.lodge_access_tuples_exist() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (SELECT 1 FROM public.access_tuples)
$fn$;

-- Saving history locks the exact source rows before reading their requirements.
-- A writer already holds those rows (its own row lock, or the key-share lock a
-- child row's foreign key takes on its parent), so a capture waits for writers in
-- flight and later writers wait for the capture. Writers therefore never lock an
-- asset that has no saved history, and bulk loads take no per-row advisory locks.
CREATE OR REPLACE FUNCTION lodge_private.lock_history_source_rows(p_kind text, p_ids uuid[])
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source_table text := CASE WHEN p_kind = 'model_studio' THEN 'projects'
        ELSE lodge_private.access_asset_table(p_kind) END;
BEGIN
    IF source_table IS NULL OR p_ids IS NULL OR cardinality(p_ids) = 0 THEN
        RETURN;
    END IF;
    EXECUTE format(
        'SELECT 1 FROM public.%I WHERE id = ANY($1) ORDER BY id FOR UPDATE', source_table
    ) USING p_ids;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.history_workspace_asset_kind(p_kind text)
RETURNS text LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $fn$
    SELECT CASE p_kind
        WHEN 'document_workspace' THEN 'document_workspace'
        WHEN 'network' THEN 'network_workspace'
        WHEN 'transform' THEN 'transform'
        WHEN 'spreadsheet' THEN 'spreadsheet_workspace'
        WHEN 'ontology' THEN 'ontology_workspace'
        WHEN 'app' THEN 'app_workspace'
        WHEN 'publication' THEN 'published_dataset'
        WHEN 'workflow_automation' THEN 'workflow_automation'
        WHEN 'model_studio' THEN 'model_studio'
        WHEN 'video' THEN 'video_workspace'
    END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.history_source_state(p_kind text, p_id uuid)
RETURNS TABLE(project_id uuid, tenant_id uuid, requirement uuid, payload_requirement uuid, payload_resolved boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source_table text := lodge_private.access_asset_table(p_kind);
BEGIN
    IF p_kind = 'model_studio' THEN
        RETURN QUERY SELECT p.id, p.tenant_id, NULL::uuid, NULL::uuid, TRUE FROM public.projects p
        WHERE p.id = p_id;
    ELSIF source_table IS NOT NULL THEN
        RETURN QUERY EXECUTE format(
            'SELECT r.project_id, COALESCE(r.tenant_id, p.tenant_id), r.access_tuple_id, '
            'lodge_private.history_payload_requirement(r.project_id, $2, r.id, r.access_tuple_id), '
            'lodge_private.history_graph_inputs_resolved($2, r.id) '
            'FROM public.%I r LEFT JOIN public.projects p ON p.id = r.project_id '
            'WHERE r.id = $1', source_table
        ) USING p_id, p_kind;
    END IF;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.allocate_history_version() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.lock_history_source_rows(NEW.asset_kind, ARRAY[NEW.asset_id]);
    PERFORM pg_advisory_xact_lock(hashtextextended('asset_version:' || NEW.asset_kind || ':' || NEW.asset_id, 0));
    IF NEW.version_number = 0 OR (
        NOT lodge_private.history_caller_is_privileged() AND EXISTS (
            SELECT 1 FROM public.asset_versions h WHERE h.asset_kind=NEW.asset_kind
                AND h.asset_id=NEW.asset_id AND h.version_number=NEW.version_number
                AND h.project_branch_id IS NOT DISTINCT FROM NEW.project_branch_id
                AND (h.access_parent_resolved IS NOT TRUE
                    OR NOT lodge_private.history_caller_can_read(h.project_id,h.tenant_id,h.access_tuple_id))
        )
    ) THEN
        SELECT COALESCE(max(version_number), 0) + 1 INTO NEW.version_number
        FROM public.asset_versions WHERE asset_kind = NEW.asset_kind AND asset_id = NEW.asset_id;
    END IF;
    RETURN NEW;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_history_label_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    privileged boolean;
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE')
    INTO privileged FROM pg_roles r JOIN pg_class c ON c.oid = TG_RELID
    WHERE r.rolname = current_user;
    IF NOT privileged AND (
        (TG_OP = 'INSERT' AND (NEW.own_access_tuple_id IS NOT NULL
            OR NEW.access_tuple_id IS NOT NULL
            OR NEW.access_parent_resolved IS NOT NULL OR NEW.access_origin_known))
        OR (TG_OP = 'UPDATE' AND (
            NEW.own_access_tuple_id IS DISTINCT FROM OLD.own_access_tuple_id
            OR NEW.access_tuple_id IS DISTINCT FROM OLD.access_tuple_id
            OR NEW.access_parent_resolved IS DISTINCT FROM OLD.access_parent_resolved
            OR NEW.access_origin_known IS DISTINCT FROM OLD.access_origin_known
            OR NEW.project_id IS DISTINCT FROM OLD.project_id
            OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
        ))
    ) THEN
        RAISE EXCEPTION 'history access can only be changed by governance' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.capture_history_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    kind text;
    previous_kind text;
    asset uuid;
    previous_asset uuid;
BEGIN
    IF TG_ARGV[0] = 'workspace' THEN
        kind := lodge_private.history_workspace_asset_kind(NEW.workspace_kind);
        asset := NEW.workspace_id;
        IF TG_OP = 'UPDATE' THEN
            previous_kind := lodge_private.history_workspace_asset_kind(OLD.workspace_kind);
            previous_asset := OLD.workspace_id;
        END IF;
    ELSIF TG_ARGV[0] = 'datatable' THEN
        kind := 'datatable'; asset := NEW.datatable_id;
        IF TG_OP = 'UPDATE' THEN
            previous_kind := kind; previous_asset := OLD.datatable_id;
        END IF;
    ELSIF TG_ARGV[0] = 'ontology_operation' THEN
        kind := 'ontology_operation'; asset := NEW.operation_run_id;
        IF TG_OP = 'UPDATE' THEN
            previous_kind := kind; previous_asset := OLD.operation_run_id;
        END IF;
    ELSE
        kind := NEW.asset_kind; asset := NEW.asset_id;
        IF TG_OP = 'UPDATE' THEN
            previous_kind := OLD.asset_kind; previous_asset := OLD.asset_id;
        END IF;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF kind IS NOT DISTINCT FROM previous_kind AND asset = previous_asset THEN
            RETURN NEW;
        END IF;
        IF kind IS DISTINCT FROM previous_kind OR NOT EXISTS (
            SELECT 1 FROM lodge_private.asset_access_instances a
            JOIN lodge_private.asset_access_instances b ON b.project_id = a.project_id
                AND b.asset_kind = a.asset_kind AND b.logical_asset_id = a.logical_asset_id
            WHERE a.asset_kind = previous_kind AND a.asset_id = previous_asset
                AND b.asset_id = asset AND a.project_id = OLD.project_id
        ) THEN
            RAISE EXCEPTION 'history source must retain its logical identity' USING ERRCODE = '23514';
        END IF;
    END IF;
    PERFORM lodge_private.lock_history_source_rows(kind, ARRAY[asset]);
    PERFORM pg_advisory_xact_lock(hashtextextended('asset_version:' || kind || ':' || asset, 0));
    SELECT * INTO source FROM lodge_private.history_source_state(kind, asset);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'history requires an existing source asset' USING ERRCODE = '23514';
    END IF;
    IF NEW.project_id IS NOT NULL AND NEW.project_id IS DISTINCT FROM source.project_id THEN
        RAISE EXCEPTION 'history source belongs to another project' USING ERRCODE = '23514';
    END IF;
    IF NEW.tenant_id IS NOT NULL AND source.tenant_id IS NOT NULL
        AND NEW.tenant_id IS DISTINCT FROM source.tenant_id THEN
        RAISE EXCEPTION 'history source belongs to another tenant' USING ERRCODE = '23514';
    END IF;
    NEW.project_id := source.project_id;
    NEW.tenant_id := COALESCE(NEW.tenant_id, source.tenant_id);
    NEW.own_access_tuple_id := public.lodge_combine_access_tuples(
        source.project_id, ARRAY[NEW.own_access_tuple_id, source.payload_requirement]
    );
    NEW.access_tuple_id := NEW.own_access_tuple_id;
    NEW.access_parent_resolved := source.payload_resolved;
    NEW.access_origin_known := TRUE;
    INSERT INTO lodge_private.history_access_sources(project_id, asset_kind, asset_id)
    VALUES (source.project_id, kind, asset) ON CONFLICT DO NOTHING;
    RETURN NEW;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.refresh_history_access(
    p_kind text, p_id uuid, p_extra uuid[] DEFAULT NULL,
    p_project uuid DEFAULT NULL, p_tenant uuid DEFAULT NULL, p_deleted boolean DEFAULT FALSE,
    p_payload_extra uuid[] DEFAULT NULL
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source record;
    source_found boolean := FALSE;
    payload_requirement uuid;
    payload_resolved boolean := TRUE;
    project_tenant_matches boolean := FALSE;
    project_assignment text;
    target_table text;
    kind_test text;
    id_column text;
    updated integer;
    total_updated integer := 0;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('asset_version:' || p_kind || ':' || p_id, 0));
    IF NOT p_deleted THEN
        SELECT * INTO source FROM lodge_private.history_source_state(p_kind, p_id);
        source_found := FOUND;
        IF source_found THEN
            p_project := source.project_id;
            p_tenant := source.tenant_id;
            payload_requirement := source.payload_requirement;
            payload_resolved := source.payload_resolved;
        END IF;
    END IF;
    IF p_project IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.projects WHERE id = p_project) THEN
        p_project := NULL;
        p_tenant := NULL;
        p_extra := NULL;
        source_found := FALSE;
        payload_requirement := NULL;
        p_payload_extra := NULL;
    END IF;
    SELECT EXISTS (SELECT 1 FROM public.projects
        WHERE id=p_project AND tenant_id IS NOT DISTINCT FROM p_tenant) INTO project_tenant_matches;
    FOR target_table, kind_test, id_column IN
        SELECT * FROM (VALUES
            ('asset_versions', 'h.asset_kind = $1', 'asset_id'),
            ('collab_documents', 'h.asset_kind = $1', 'asset_id'),
            ('workspace_snapshots', 'lodge_private.history_workspace_asset_kind(h.workspace_kind) = $1', 'workspace_id'),
            ('datatable_schema_snapshots', '$1 = ''datatable''', 'datatable_id'),
            ('ontology_operation_input_snapshots', '$1 = ''ontology_operation''', 'operation_run_id')
        ) sources(table_name, kind_condition, parent_column)
    LOOP
        project_assignment := CASE WHEN target_table='ontology_operation_input_snapshots' THEN ''
            ELSE 'project_id = CASE WHEN x.compatible THEN $3 ELSE h.project_id END, ' END;
        EXECUTE format(
            'WITH projected AS MATERIALIZED ('
            'SELECT h.id, '
            '(NOT h.access_origin_known OR h.project_id IS NOT DISTINCT FROM $3) '
            'AND (h.project_id IS NULL OR h.project_id IS NOT DISTINCT FROM $3) '
            'AND (h.tenant_id IS NULL OR $4 IS NULL OR h.tenant_id = $4 '
            'OR (h.access_origin_known AND h.project_id=$3 AND $10)) '
            'AND NOT (h.access_parent_resolved IS FALSE AND NOT h.access_origin_known) AS compatible, '
            'CASE WHEN $3 IS NOT NULL AND (h.project_id IS NULL OR h.project_id = $3) '
            'THEN public.lodge_combine_access_tuples($3, ARRAY[h.own_access_tuple_id, $5] || $6 || $8) '
            'ELSE h.own_access_tuple_id END AS requirement '
            'FROM public.%I h WHERE %s AND h.%I = $2) '
            'UPDATE public.%I h SET %s'
            'tenant_id = CASE WHEN x.compatible THEN COALESCE($4, h.tenant_id) ELSE h.tenant_id END, '
            'own_access_tuple_id = x.requirement, access_tuple_id = x.requirement, '
            'access_origin_known = h.access_origin_known OR (x.compatible AND ($7 OR $9)), '
            'access_parent_resolved = x.compatible AND $7 '
            'FROM projected x WHERE h.id = x.id', target_table, kind_test, id_column, target_table, project_assignment
        ) USING p_kind, p_id, p_project, p_tenant, payload_requirement,
            COALESCE(p_extra, ARRAY[]::uuid[]), source_found AND payload_resolved,
            COALESCE(p_payload_extra, ARRAY[]::uuid[]), p_deleted, project_tenant_matches;
        GET DIAGNOSTICS updated = ROW_COUNT;
        total_updated := total_updated + updated;
    END LOOP;
    IF total_updated > 0 THEN
        INSERT INTO lodge_private.history_access_sources(project_id, asset_kind, asset_id)
        VALUES (p_project, p_kind, p_id) ON CONFLICT DO NOTHING;
    END IF;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.propagate_history_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    asset uuid;
    project uuid;
    tenant uuid;
    previous_requirement uuid;
BEGIN
    IF TG_ARGV[0] = 'model_studio' THEN
        IF TG_OP = 'DELETE' THEN
            asset := OLD.id; project := OLD.id; tenant := OLD.tenant_id;
        ELSE
            asset := NEW.id; project := NEW.id; tenant := NEW.tenant_id;
        END IF;
        IF TG_OP = 'UPDATE' AND NEW.id = OLD.id
            AND NEW.tenant_id IS NOT DISTINCT FROM OLD.tenant_id THEN
            RETURN NULL;
        END IF;
    ELSE
        IF TG_OP = 'UPDATE' AND NEW.id = OLD.id
            AND NEW.project_id IS NOT DISTINCT FROM OLD.project_id
            AND NEW.tenant_id IS NOT DISTINCT FROM OLD.tenant_id
            AND NEW.access_tuple_id IS NOT DISTINCT FROM OLD.access_tuple_id THEN
            RETURN NULL;
        END IF;
        IF TG_OP = 'DELETE' THEN
            asset := OLD.id; project := OLD.project_id; tenant := OLD.tenant_id;
            previous_requirement := OLD.access_tuple_id;
        ELSE
            asset := NEW.id; project := NEW.project_id; tenant := NEW.tenant_id;
            IF TG_OP = 'UPDATE' AND OLD.project_id IS NOT DISTINCT FROM NEW.project_id THEN
                previous_requirement := OLD.access_tuple_id;
            END IF;
        END IF;
    END IF;
    IF TG_ARGV[0] IN ('entity', 'relationship') THEN
        IF TG_OP = 'UPDATE' THEN
            IF OLD.project_id IS NOT DISTINCT FROM NEW.project_id AND OLD.id<>NEW.id THEN
                PERFORM lodge_private.move_history_graph_input_source(TG_ARGV[0], OLD.id, NEW.id, project);
            ELSIF OLD.project_id IS DISTINCT FROM NEW.project_id THEN
                PERFORM lodge_private.refresh_history_graph_inputs(
                    TG_ARGV[0], OLD.id, ARRAY[OLD.access_tuple_id], OLD.project_id, p_unavailable => TRUE
                );
            END IF;
        END IF;
        PERFORM lodge_private.refresh_history_graph_inputs(
            TG_ARGV[0], asset, ARRAY[previous_requirement], project
        );
    END IF;
    IF NOT EXISTS (SELECT 1 FROM lodge_private.history_access_sources
        WHERE asset_kind = TG_ARGV[0] AND (asset_id = asset OR (TG_OP = 'UPDATE' AND asset_id = OLD.id))) THEN
        RETURN NULL;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended('asset_version:' || TG_ARGV[0] || ':' || asset, 0));
    PERFORM lodge_private.refresh_history_access(
        TG_ARGV[0], asset, ARRAY[previous_requirement], project, tenant, TG_OP = 'DELETE'
    );
    IF TG_OP = 'UPDATE' AND NEW.id <> OLD.id THEN
        PERFORM lodge_private.refresh_history_access(
            TG_ARGV[0], OLD.id, ARRAY[previous_requirement], project, tenant, TRUE
        );
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION public.reject_ontology_operation_input_snapshot_rewrite()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF (to_jsonb(NEW) - ARRAY['tenant_id', 'project_branch_id', 'own_access_tuple_id',
                            'access_tuple_id', 'access_parent_resolved',
                            'access_origin_known'])
        IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['tenant_id', 'project_branch_id',
                            'own_access_tuple_id', 'access_tuple_id',
                            'access_parent_resolved', 'access_origin_known']) THEN
        RAISE EXCEPTION 'ontology_operation_input_snapshots content is immutable'
            USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_history_payload_immutable() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF (to_jsonb(NEW)->TG_ARGV[0]) IS DISTINCT FROM (to_jsonb(OLD)->TG_ARGV[0]) THEN
        RAISE EXCEPTION 'saved history content is immutable' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$fn$;

REVOKE ALL ON ALL TABLES IN SCHEMA lodge_private FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
