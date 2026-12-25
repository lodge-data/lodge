-- Reads never use grants derived from inputs that have already changed.
CREATE FUNCTION lodge_private.revoke_rule_grants(
    p_project uuid, p_kind text DEFAULT NULL, p_id text DEFAULT NULL
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    DELETE FROM public.access_principal_grants g
    USING public.access_rules r
    WHERE r.project_id = p_project AND r.kind = 'grant' AND g.source_id = r.id
      AND g.project_id = p_project
      AND (p_kind IS NULL OR (g.principal_kind = p_kind AND g.principal_id = p_id));
END
$fn$;

-- The policy calls this as an uncorrelated ARRAY subquery: one InitPlan per
-- statement, independent of the number of content rows scanned.
CREATE FUNCTION lodge_pending_access_projects() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT DISTINCT r.project_id FROM public.access_rules r
    JOIN public.projects p ON p.id = r.project_id
    WHERE r.enabled AND r.kind = 'classification' AND r.applied_version <> r.version
      AND (p.tenant_id IS NULL OR p.tenant_id =
           NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
$fn$;
REVOKE ALL ON FUNCTION lodge_pending_access_projects() FROM PUBLIC;

-- Temporary holds are separate from immutable access tuples. Snapshot history
-- must never retain a transient nobody-held marker as a permanent requirement.
CREATE FUNCTION lodge_access_held_targets() RETURNS TABLE(kind text, id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT h.target_kind, coalesce(i.asset_id, h.target_id)
    FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id = h.project_id
    LEFT JOIN lodge_private.asset_access_instances i ON i.project_id = h.project_id
        AND i.asset_kind = h.target_kind AND i.logical_asset_id = h.target_id
    WHERE p.tenant_id IS NULL OR p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid
$fn$;
CREATE FUNCTION lodge_access_held_ids(p_kind text) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT id FROM public.lodge_access_held_targets() WHERE kind = p_kind
$fn$;
CREATE FUNCTION lodge_access_held_history(p_family text) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT h.id FROM public.asset_versions h JOIN public.lodge_access_held_targets() x
        ON x.kind = h.asset_kind AND x.id = h.asset_id WHERE p_family = 'asset_versions'
    UNION ALL SELECT h.id FROM public.collab_documents h JOIN public.lodge_access_held_targets() x
        ON x.kind = h.asset_kind AND x.id = h.asset_id WHERE p_family = 'collab_documents'
    UNION ALL SELECT h.id FROM public.workspace_snapshots h JOIN public.lodge_access_held_targets() x
        ON x.kind = lodge_private.history_workspace_asset_kind(h.workspace_kind) AND x.id = h.workspace_id
        WHERE p_family = 'workspace_snapshots'
    UNION ALL SELECT h.id FROM public.datatable_schema_snapshots h JOIN public.lodge_access_held_targets() x
        ON x.kind = 'datatable' AND x.id = h.datatable_id WHERE p_family = 'datatable_schema_snapshots'
    UNION ALL SELECT h.id FROM public.ontology_operation_input_snapshots h JOIN public.lodge_access_held_targets() x
        ON x.kind = 'ontology_operation' AND x.id = h.operation_run_id WHERE p_family = 'ontology_operation_input_snapshots'
$fn$;
REVOKE ALL ON FUNCTION lodge_access_held_targets() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_access_held_ids(text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_access_held_history(text) FROM PUBLIC;

CREATE FUNCTION lodge_private.invalidate_rule_dependents(p_project uuid, p_kind text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    -- Relationship and lineage expressions can depend on either endpoint. Their
    -- current grants are withdrawn in the writer's transaction, before refresh.
    IF EXISTS (SELECT 1 FROM public.access_rules r WHERE r.project_id = p_project
               AND r.enabled AND r.kind = 'grant' AND p_kind = ANY(r.watch_kinds)) THEN
        PERFORM lodge_private.revoke_rule_grants(p_project);
        PERFORM lodge_private.enqueue_principal_work(NULL, p_project, NULL, NULL);
    END IF;
    WITH affected AS (
        UPDATE public.access_rules SET applied_version = 0
        WHERE project_id = p_project AND enabled AND kind = 'classification'
          AND p_kind = ANY(watch_kinds)
          AND jsonb_path_exists(definition, '$.** ? (@.source == "related")')
        RETURNING id, tenant_id, project_id
    )
    INSERT INTO public.access_work(tenant_id, project_id, kind, rule_id, payload)
    SELECT a.tenant_id, a.project_id, 'rule_apply', a.id,
           '{"rule_kind":"classification"}'::jsonb FROM affected a
    WHERE NOT EXISTS (SELECT 1 FROM public.access_work w WHERE w.rule_id = a.id
                      AND w.kind = 'rule_apply' AND w.status IN ('queued', 'running'));
END
$fn$;

CREATE FUNCTION lodge_private.on_related_record_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NEW.project_id IS NOT NULL AND lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN
        PERFORM lodge_private.invalidate_rule_dependents(NEW.project_id, TG_ARGV[0]);
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_relationship_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF OLD.project_id IS NOT NULL AND lodge_private.rules_watch(OLD.project_id, 'relationship') THEN
        PERFORM lodge_private.invalidate_rule_dependents(OLD.project_id, 'relationship');
        PERFORM lodge_private.enqueue_record(OLD.tenant_id, OLD.project_id, 'entity', OLD.from_entity_id::text);
        PERFORM lodge_private.enqueue_record(OLD.tenant_id, OLD.project_id, 'entity', OLD.to_entity_id::text);
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_record_update() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    ignored text[] := ARRAY['own_access_tuple_id', 'access_tuple_id', 'updated_at'];
    old_data jsonb := to_jsonb(OLD) - ignored;
    new_data jsonb := to_jsonb(NEW) - ignored;
BEGIN
    IF NEW.project_id IS NULL OR old_data = new_data
       OR NOT lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN
        RETURN NULL;
    END IF;
    IF lodge_private.rules_select(NEW.project_id, TG_ARGV[0]) THEN
        PERFORM lodge_private.hold_access_record(NEW.project_id, TG_ARGV[0], NEW.id);
    END IF;
    PERFORM lodge_private.invalidate_rule_dependents(NEW.project_id, TG_ARGV[0]);
    PERFORM lodge_private.enqueue_record(NEW.tenant_id, NEW.project_id, TG_ARGV[0], NEW.id::text);
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_principal_input_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    changed jsonb;
    project uuid;
    principal text;
    principal_type text;
    affected record;
BEGIN
    FOR changed IN
        SELECT to_jsonb(OLD) WHERE TG_OP IN ('UPDATE', 'DELETE')
        UNION ALL SELECT to_jsonb(NEW) WHERE TG_OP IN ('INSERT', 'UPDATE')
    LOOP
        project := NULLIF(changed->>'project_id', '')::uuid;
        principal := coalesce(changed->>'user_id', changed->>'principal_id');
        IF changed ? 'group_id' AND changed->>'group_id' IS NOT NULL
            AND TG_TABLE_NAME <> 'group_members' THEN
            principal := NULL;
        END IF;
        principal_type := CASE WHEN principal IS NULL THEN NULL
                              ELSE coalesce(changed->>'principal_kind', 'user') END;
        FOR affected IN SELECT p.id FROM public.projects p
            WHERE (project IS NULL OR p.id = project)
              AND (NULLIF(changed->>'tenant_id', '') IS NULL
                   OR p.tenant_id = (changed->>'tenant_id')::uuid)
        LOOP
            PERFORM lodge_private.revoke_rule_grants(affected.id, principal_type, principal);
        END LOOP;
        PERFORM lodge_private.enqueue_principal_work(
            NULLIF(changed->>'tenant_id', '')::uuid, project, principal_type, principal
        );
    END LOOP;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.on_rule_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.version = OLD.version AND NEW.enabled = OLD.enabled THEN
        RETURN NULL;
    END IF;
    IF OLD.kind = 'grant' THEN
        DELETE FROM public.access_principal_grants
        WHERE project_id = OLD.project_id AND source_id = OLD.id;
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_access_rule_changed AFTER UPDATE OR DELETE ON access_rules
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_rule_change();

REVOKE ALL ON FUNCTION lodge_private.revoke_rule_grants(uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.hold_access_record(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.invalidate_rule_dependents(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_rule_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_related_record_insert() FROM PUBLIC;
