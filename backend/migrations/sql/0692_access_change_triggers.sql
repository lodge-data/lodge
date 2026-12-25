CREATE TABLE lodge_private.access_record_holds (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    target_kind text NOT NULL,
    target_id uuid NOT NULL,
    source_kind text NOT NULL DEFAULT 'rule' CHECK (source_kind IN ('rule','maintenance')),
    PRIMARY KEY (project_id, target_kind, target_id)
);
CREATE FUNCTION lodge_private.hold_access_record(p_project uuid, p_kind text, p_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    INSERT INTO lodge_private.access_record_holds(project_id, target_kind, target_id)
    VALUES (p_project, p_kind, lodge_private.logical_access_target(p_project, p_kind, p_id))
    ON CONFLICT DO NOTHING;
END
$fn$;
CREATE FUNCTION lodge_private.rules_watch(p_project uuid, p_kind text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.access_rules
        WHERE project_id = p_project AND enabled AND p_kind = ANY(watch_kinds)
    )
$fn$;

CREATE FUNCTION lodge_private.rules_select(p_project uuid, p_kind text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.access_rules
        WHERE project_id = p_project AND enabled AND kind = 'classification'
          AND (definition #> '{selector,asset_kinds}') ? p_kind
    )
$fn$;

-- A change a trigger saw always needs the full reclassification, including
-- dependents, even when the record is already queued as someone's dependent.
CREATE FUNCTION lodge_private.enqueue_record(
    p_tenant uuid, p_project uuid, p_kind text, p_id text
) RETURNS void LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO public.access_work(tenant_id, project_id, kind, asset_kind, target_id)
    VALUES (p_tenant, p_project, 'record', p_kind, p_id)
    ON CONFLICT (project_id, asset_kind, target_id) WHERE kind = 'record' AND status = 'queued'
    DO UPDATE SET payload = access_work.payload - 'expand'
$fn$;

CREATE FUNCTION lodge_private.enqueue_principal_work(
    p_tenant uuid, p_project uuid, p_kind text, p_id text
) RETURNS void LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO public.access_work(tenant_id, project_id, kind, principal_kind, target_id)
    SELECT p.tenant_id, p.id, 'principal', p_kind, p_id FROM public.projects p
    WHERE (p_project IS NULL OR p.id = p_project)
      AND p.tenant_id IS NOT DISTINCT FROM coalesce(p_tenant, p.tenant_id)
      AND EXISTS (SELECT 1 FROM public.access_rules r
                  WHERE r.project_id = p.id AND r.enabled AND r.kind = 'grant')
    ON CONFLICT DO NOTHING
$fn$;

-- AFTER INSERT: hold the new record until classified, and queue its classification.
CREATE FUNCTION lodge_private.on_record_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NEW.project_id IS NULL OR NOT lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN RETURN NULL; END IF;
    IF lodge_private.rules_select(NEW.project_id, TG_ARGV[0]) THEN
        PERFORM lodge_private.hold_access_record(NEW.project_id, TG_ARGV[0], NEW.id);
    END IF;
    PERFORM lodge_private.enqueue_record(NEW.tenant_id, NEW.project_id, TG_ARGV[0], NEW.id::text);
    RETURN NULL;
END
$fn$;

-- AFTER UPDATE: queue reclassification when something a rule could read changed.
CREATE FUNCTION lodge_private.on_record_update() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    ignored text[] := ARRAY['own_access_tuple_id', 'access_tuple_id', 'updated_at'];
    old_data jsonb;
    new_data jsonb;
BEGIN
    IF NEW.project_id IS NULL OR NOT lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN
        RETURN NULL;
    END IF;
    old_data := to_jsonb(OLD) - ignored;
    new_data := to_jsonb(NEW) - ignored;
    IF old_data = new_data OR new_data->>'project_branch_id' IS NOT NULL THEN
        RETURN NULL;
    END IF;
    PERFORM lodge_private.enqueue_record(
        NEW.tenant_id, NEW.project_id, TG_ARGV[0], NEW.id::text
    );
    RETURN NULL;
END
$fn$;

-- A deleted relationship changes what both endpoints are linked to.
CREATE FUNCTION lodge_private.on_relationship_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF OLD.project_id IS NOT NULL AND OLD.project_branch_id IS NULL
        AND lodge_private.rules_watch(OLD.project_id, 'relationship') THEN
        PERFORM lodge_private.enqueue_record(OLD.tenant_id, OLD.project_id, 'entity', OLD.from_entity_id::text);
        PERFORM lodge_private.enqueue_record(OLD.tenant_id, OLD.project_id, 'entity', OLD.to_entity_id::text);
    END IF;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.on_principal_input_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    changed jsonb;
    project uuid;
    principal text;
BEGIN
    FOR changed IN
        SELECT to_jsonb(OLD) WHERE TG_OP IN ('UPDATE', 'DELETE')
        UNION ALL SELECT to_jsonb(NEW) WHERE TG_OP IN ('INSERT', 'UPDATE')
    LOOP
        project := NULLIF(changed->>'project_id', '')::uuid;
        principal := coalesce(changed->>'user_id', changed->>'principal_id');
        -- A group-level change reaches every member, so refresh everyone.
        IF changed ? 'group_id' AND changed->>'group_id' IS NOT NULL
            AND TG_TABLE_NAME <> 'group_members' THEN
            principal := NULL;
        END IF;
        PERFORM lodge_private.enqueue_principal_work(
            NULLIF(changed->>'tenant_id', '')::uuid, project,
            CASE WHEN principal IS NULL THEN NULL
                 ELSE coalesce(changed->>'principal_kind', 'user') END,
            principal
        );
    END LOOP;
    RETURN NULL;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.hold_access_record(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.rules_watch(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.rules_select(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.enqueue_record(uuid, uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.enqueue_principal_work(uuid, uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_record_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_record_update() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_relationship_delete() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_principal_input_change() FROM PUBLIC;
