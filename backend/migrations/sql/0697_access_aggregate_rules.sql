-- One disclosure history per project prevents a new rule or policy id from
-- resetting the overlap and successive-release checks.
CREATE TABLE access_aggregate_disclosure_policies (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO access_aggregate_disclosure_policies(tenant_id, project_id) SELECT tenant_id, id FROM projects;
CREATE FUNCTION lodge_private.create_aggregate_disclosure_policy() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    INSERT INTO public.access_aggregate_disclosure_policies(tenant_id, project_id) VALUES (NEW.tenant_id, NEW.id);
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_aggregate_disclosure_policy AFTER INSERT ON projects FOR EACH ROW
EXECUTE FUNCTION lodge_private.create_aggregate_disclosure_policy();
CREATE TABLE access_aggregate_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    current_version integer NOT NULL DEFAULT 1 CHECK (current_version >= 1),
    enabled boolean NOT NULL DEFAULT true,
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, name),
    UNIQUE (id, project_id)
);
CREATE TABLE access_aggregate_rule_versions (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL,
    version integer NOT NULL CHECK (version >= 1),
    definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
    created_by uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    approved_by uuid,
    approved_at timestamptz,
    revoked_at timestamptz,
    authority_snapshot jsonb NOT NULL DEFAULT '[]'::jsonb,
    source_snapshot jsonb NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (rule_id, version),
    FOREIGN KEY (rule_id, project_id) REFERENCES access_aggregate_rules(id, project_id) ON DELETE CASCADE,
    CHECK ((approved_by IS NULL) = (approved_at IS NULL))
);
CREATE INDEX ix_access_aggregate_versions_project ON access_aggregate_rule_versions(project_id);
-- Only the approval worker attests to a scanned cohort. A request holding a
-- benchmark receipt can create and revoke versions but never write approval
-- evidence, whether on INSERT or on an unapproved version.
CREATE FUNCTION lodge_aggregate_version_immutable() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF (NEW.approved_by IS NOT NULL OR NEW.approved_at IS NOT NULL
            OR NEW.authority_snapshot IS DISTINCT FROM '[]'::jsonb OR NEW.source_snapshot IS DISTINCT FROM '[]'::jsonb)
           AND NOT lodge_private.history_caller_is_privileged() THEN
            RAISE EXCEPTION 'benchmark approval is written only by the approval worker' USING ERRCODE = '42501';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM public.projects WHERE id = OLD.project_id) THEN RETURN OLD; END IF;
    IF TG_OP = 'DELETE' OR (to_jsonb(NEW) - ARRAY['approved_by','approved_at','revoked_at','authority_snapshot','source_snapshot'])
       IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['approved_by','approved_at','revoked_at','authority_snapshot','source_snapshot']) THEN
        RAISE EXCEPTION 'benchmark definitions are immutable; create a new version' USING ERRCODE = '23514';
    END IF;
    IF OLD.approved_at IS NOT NULL AND (NEW.approved_at,NEW.approved_by,NEW.authority_snapshot,NEW.source_snapshot)
       IS DISTINCT FROM (OLD.approved_at,OLD.approved_by,OLD.authority_snapshot,OLD.source_snapshot) THEN
        RAISE EXCEPTION 'benchmark approval is immutable' USING ERRCODE = '23514';
    END IF;
    IF (NEW.approved_at,NEW.approved_by,NEW.authority_snapshot,NEW.source_snapshot)
       IS DISTINCT FROM (OLD.approved_at,OLD.approved_by,OLD.authority_snapshot,OLD.source_snapshot)
       AND NOT lodge_private.history_caller_is_privileged() THEN
        RAISE EXCEPTION 'benchmark approval is written only by the approval worker' USING ERRCODE = '42501';
    END IF;
    IF OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at THEN
        RAISE EXCEPTION 'benchmark approval cannot be unrevoked' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_aggregate_version_immutable() FROM PUBLIC;
CREATE TRIGGER lodge_aggregate_version_immutable BEFORE INSERT OR UPDATE OR DELETE ON access_aggregate_rule_versions
FOR EACH ROW EXECUTE FUNCTION lodge_aggregate_version_immutable();
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;

-- Approval may inspect a source's policy, never its private values. The receipt
-- names the exact benchmark rule and every source must be in its current version.
CREATE FUNCTION lodge_aggregate_source_requirements(p_project uuid, p_rule uuid, p_kind text, p_id uuid)
RETURNS TABLE(tuple_id uuid, scopes jsonb, markings uuid[])
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    definition jsonb;
    source jsonb;
    root record;
    root_table text;
    logical_id uuid;
BEGIN
    IF NOT lodge_private.history_caller_is_privileged() AND NOT public.lodge_access_admin_write_allowed(p_project, 'aggregates', p_rule::text) THEN
        RAISE EXCEPTION 'benchmark administration receipt required' USING ERRCODE = '42501';
    END IF;
    SELECT v.definition INTO definition FROM public.access_aggregate_rules r
    JOIN public.access_aggregate_rule_versions v ON v.rule_id=r.id AND v.version=r.current_version
    WHERE r.id=p_rule AND r.project_id=p_project;
    SELECT item INTO source FROM jsonb_array_elements(definition->'sources') item
    WHERE item->>'kind'=p_kind AND item->>'id'=p_id::text;
    root_table := lodge_private.access_asset_table(p_kind);
    IF source IS NULL OR root_table IS NULL THEN
        RAISE EXCEPTION 'source is outside the benchmark definition' USING ERRCODE = '42501';
    END IF;
    EXECUTE format('SELECT project_id,tenant_id,access_tuple_id FROM public.%I WHERE id=$1',root_table)
        INTO root USING p_id;
    IF root.project_id IS DISTINCT FROM p_project OR NOT lodge_private.history_caller_can_read(
        root.project_id,root.tenant_id,root.access_tuple_id) THEN
        RAISE EXCEPTION 'benchmark source is unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id=p_project AND asset_kind=p_kind AND asset_id=p_id),p_id) INTO logical_id;
    RETURN QUERY SELECT DISTINCT t.id,t.scope_requirements,t.markings FROM public.access_tuples t
    WHERE t.project_id=p_project AND t.id IN (
        SELECT root.access_tuple_id
        UNION SELECT c.access_tuple_id FROM public.access_column_requirements c
            WHERE p_kind='datatable' AND c.project_id=p_project AND c.datatable_id=p_id
              AND c.column_name IN (SELECT lower(value) FROM jsonb_array_elements_text(source->'properties'))
        UNION SELECT c.tuple_id FROM lodge_private.property_rule_contributions c
            WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=logical_id
              AND c.property_name IN (SELECT value FROM jsonb_array_elements_text(source->'properties'))
    );
END
$fn$;
REVOKE ALL ON FUNCTION lodge_aggregate_source_requirements(uuid,uuid,text,uuid) FROM PUBLIC;
