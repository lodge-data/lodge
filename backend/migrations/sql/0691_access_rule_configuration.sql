-- Vocabulary is administered through the API: a dimension or key grants nobody
-- anything. Integrity stays in the validate trigger and the delete guard below.
DO $block$
DECLARE
    relation text;
    policy text;
BEGIN
    FOREACH relation IN ARRAY ARRAY['access_dimensions', 'access_keys'] LOOP
        FOREACH policy IN ARRAY ARRAY[
            'lodge_access_no_insert', 'lodge_access_no_update', 'lodge_access_no_delete',
            'lodge_access_private'
        ] LOOP
            EXECUTE format('DROP POLICY %I ON %I', policy, relation);
        END LOOP;
    END LOOP;
    -- Who holds which key, and which combinations exist, is readable by the
    -- tenant's administrators through the API. Writes stay with the governance
    -- worker's privileged transaction.
    FOREACH relation IN ARRAY ARRAY['access_principal_grants', 'access_tuples'] LOOP
        EXECUTE format('DROP POLICY lodge_access_private ON %I', relation);
    END LOOP;
END
$block$;

CREATE FUNCTION lodge_access_vocabulary_delete_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    needle text := OLD.id::text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.projects WHERE id = OLD.project_id) THEN
        RETURN OLD;
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(OLD.project_id::text, 1963));
    IF EXISTS (
        SELECT 1 FROM public.access_rules r
        WHERE r.project_id = OLD.project_id AND position(needle in r.definition::text) > 0
    ) OR EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE t.project_id = OLD.project_id
          AND (position(needle in t.scope_requirements::text) > 0 OR OLD.id = ANY(t.markings))
    ) OR EXISTS (
        SELECT 1 FROM public.access_principal_grants g
        WHERE g.project_id = OLD.project_id AND (g.key_id = OLD.id OR g.dimension_id = OLD.id)
    ) THEN
        RAISE EXCEPTION 'access vocabulary is still in use' USING ERRCODE = '23503';
    END IF;
    RETURN OLD;
END
$fn$;
CREATE TRIGGER lodge_access_vocabulary_delete_guard BEFORE DELETE ON access_dimensions
    FOR EACH ROW EXECUTE FUNCTION lodge_access_vocabulary_delete_guard();
CREATE TRIGGER lodge_access_vocabulary_delete_guard BEFORE DELETE ON access_keys
    FOR EACH ROW EXECUTE FUNCTION lodge_access_vocabulary_delete_guard();

CREATE TABLE access_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('classification', 'grant')),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    enabled boolean NOT NULL DEFAULT true,
    definition jsonb NOT NULL,
    -- Asset kinds whose changes can change this rule's outcome. Triggers read it
    -- to decide whether a write needs reclassification at all.
    watch_kinds text[] NOT NULL DEFAULT '{}',
    -- Direct grants made from the People page are one managed rule per person.
    managed_for text,
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    applied_version integer NOT NULL DEFAULT 0 CHECK (applied_version >= 0),
    created_by uuid,
    updated_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (definition->>'kind' = kind),
    UNIQUE (project_id, name),
    UNIQUE (project_id, managed_for)
);
CREATE INDEX ix_access_rules_project_enabled ON access_rules(project_id) WHERE enabled;

CREATE TABLE access_key_authorities (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    dimension_id uuid NOT NULL REFERENCES access_dimensions(id) ON DELETE CASCADE,
    key_id uuid REFERENCES access_keys(id) ON DELETE CASCADE,
    holder_kind text NOT NULL CHECK (holder_kind IN ('user', 'group', 'role')),
    holder_id uuid NOT NULL,
    may_grant boolean NOT NULL DEFAULT false,
    may_assign boolean NOT NULL DEFAULT false,
    may_remove boolean NOT NULL DEFAULT false,
    created_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (may_grant OR may_assign OR may_remove),
    UNIQUE NULLS NOT DISTINCT (dimension_id, key_id, holder_kind, holder_id)
);
CREATE INDEX ix_access_key_authorities_holder
    ON access_key_authorities(project_id, holder_kind, holder_id);

-- The record that represents a person (their Person or Athlete entity).
CREATE TABLE access_principal_links (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    principal_kind text NOT NULL CHECK (principal_kind IN ('user', 'service_account', 'guest')),
    principal_id text NOT NULL CHECK (length(btrim(principal_id)) > 0),
    entity_id uuid NOT NULL,
    linked_by uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, principal_kind, principal_id, entity_id)
);
CREATE INDEX ix_access_principal_links_entity ON access_principal_links(project_id, entity_id);

-- Claims the identity provider asserted at the most recent verified sign-in.
CREATE TABLE principal_verified_claims (
    tenant_id uuid,
    principal_kind text NOT NULL CHECK (principal_kind IN ('user', 'service_account', 'guest')),
    principal_id text NOT NULL CHECK (length(btrim(principal_id)) > 0),
    issuer text NOT NULL CHECK (length(btrim(issuer)) > 0),
    claims jsonb NOT NULL CHECK (jsonb_typeof(claims) = 'object'),
    verified_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (principal_kind, principal_id, issuer)
);

-- Everything the governance worker must recompute, and the durable record of
-- rule applications, previews and access checks.
CREATE TABLE access_work (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid REFERENCES projects(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN (
        'record', 'principal', 'rule_apply', 'rule_remove', 'rule_preview', 'check_access', 'input_approve'
    )),
    asset_kind text,
    target_id text,
    principal_kind text,
    rule_id uuid,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    status text NOT NULL DEFAULT 'queued' CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'cancelling', 'cancelled')
    ),
    processed bigint NOT NULL DEFAULT 0,
    total bigint,
    cursor text,
    result jsonb,
    error text,
    attempts integer NOT NULL DEFAULT 0,
    retry_attempt_base integer NOT NULL DEFAULT 0 CHECK (retry_attempt_base BETWEEN 0 AND attempts),
    requested_by uuid,
    lease_until timestamptz,
    -- Wall-clock, not transaction start: work queued twice in one transaction keeps its order.
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    finished_at timestamptz,
    CHECK ((kind = 'record') = (asset_kind IS NOT NULL AND target_id IS NOT NULL)),
    CHECK ((kind IN ('rule_apply', 'rule_remove')) = (rule_id IS NOT NULL))
);
CREATE UNIQUE INDEX ux_access_work_pending_record
    ON access_work(project_id, asset_kind, target_id) WHERE kind = 'record' AND status = 'queued';
CREATE UNIQUE INDEX ux_access_work_pending_principal
    ON access_work(project_id, coalesce(principal_kind, ''), coalesce(target_id, ''))
    WHERE kind = 'principal' AND status = 'queued';
CREATE INDEX ix_access_work_queue ON access_work(created_at) WHERE status IN ('queued', 'running');
CREATE INDEX ix_access_work_project ON access_work(project_id, kind, created_at DESC);

-- Set (or, with a null tuple, withdraw) one source's contribution for each listed
-- target without disturbing the rest of that source's contributions. Returns the
-- number of targets recomputed.
CREATE FUNCTION lodge_set_access_contributions(
    p_project uuid, p_source_kind text, p_source_id uuid, p_items jsonb
) RETURNS integer LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    item record;
    logical_id uuid;
    kinds text[] := '{}';
    ids uuid[] := '{}';
    touched integer := 0;
    target record;
BEGIN
    IF p_items IS NULL OR jsonb_typeof(p_items) <> 'array' THEN
        RAISE EXCEPTION 'access contributions must be an array' USING ERRCODE = '23514';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    FOR item IN
        SELECT i.target_kind, i.target_id, i.tuple_id
        FROM jsonb_to_recordset(p_items) AS i(target_kind text, target_id uuid, tuple_id uuid)
    LOOP
        IF item.target_kind IS NULL OR item.target_id IS NULL THEN
            RAISE EXCEPTION 'malformed access contribution' USING ERRCODE = '23514';
        END IF;
        logical_id := lodge_private.logical_access_target(p_project, item.target_kind, item.target_id);
        IF item.tuple_id IS NULL THEN
            DELETE FROM access_requirement_contributions
            WHERE project_id = p_project AND target_kind = item.target_kind
                AND target_id = logical_id AND property_name IS NULL
                AND source_kind = p_source_kind AND source_id = p_source_id;
        ELSE
            INSERT INTO access_requirement_contributions
                (tenant_id, project_id, target_kind, target_id, source_kind, source_id, tuple_id)
            SELECT p.tenant_id, p_project, item.target_kind, logical_id,
                p_source_kind, p_source_id, item.tuple_id
            FROM projects p WHERE p.id = p_project
            ON CONFLICT (project_id, target_kind, target_id, property_name, source_kind, source_id)
            DO UPDATE SET tuple_id = EXCLUDED.tuple_id;
        END IF;
        kinds := kinds || item.target_kind;
        ids := ids || logical_id;
    END LOOP;
    FOR target IN
        SELECT DISTINCT t.kind AS target_kind, t.id AS target_id
        FROM unnest(kinds, ids) AS t(kind, id) ORDER BY 1, 2
    LOOP
        PERFORM lodge_recompute_access_requirement(p_project, target.target_kind, target.target_id);
        touched := touched + 1;
    END LOOP;
    RETURN touched;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_set_access_contributions(uuid, text, uuid, jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.validate_access_configuration_scope() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid;
BEGIN
    IF TG_TABLE_NAME = 'access_work' AND NEW.project_id IS NULL THEN
        IF to_jsonb(NEW)->>'kind' <> 'principal' THEN
            RAISE EXCEPTION 'only principal refresh work may span projects' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    SELECT tenant_id INTO tenant FROM public.projects WHERE id = NEW.project_id;
    IF NOT FOUND OR NEW.tenant_id IS DISTINCT FROM tenant THEN
        RAISE EXCEPTION 'access configuration project and tenant do not match' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'access_key_authorities' THEN
        IF NOT EXISTS (SELECT 1 FROM public.access_dimensions WHERE id = NEW.dimension_id AND project_id = NEW.project_id)
           OR (NEW.key_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.access_keys
               WHERE id = NEW.key_id AND dimension_id = NEW.dimension_id AND project_id = NEW.project_id)) THEN
            RAISE EXCEPTION 'authority vocabulary belongs to another project' USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_principal_links' THEN
        IF NOT EXISTS (SELECT 1 FROM public.entities WHERE id = NEW.entity_id AND project_id = NEW.project_id
                       AND tenant_id IS NOT DISTINCT FROM tenant) THEN
            RAISE EXCEPTION 'linked record belongs to another project' USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_rules' THEN
        IF NEW.definition->>'target'='table_rows' AND NOT EXISTS (
            SELECT 1 FROM public.data_tables d WHERE d.id=(NEW.definition->>'table_id')::uuid
              AND d.project_id=NEW.project_id AND d.tenant_id IS NOT DISTINCT FROM tenant
              AND %MAIN_OWNED_DATA_TABLE%
        ) THEN RAISE EXCEPTION 'row rule table belongs to another project' USING ERRCODE='23514'; END IF;
    ELSIF TG_TABLE_NAME = 'access_work' THEN
        IF EXISTS (SELECT 1 FROM public.access_rules WHERE id = (to_jsonb(NEW)->>'rule_id')::uuid AND project_id <> NEW.project_id) THEN
            RAISE EXCEPTION 'work rule belongs to another project' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_access_scope_guard BEFORE INSERT OR UPDATE ON access_rules
FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_access_configuration_scope();
CREATE TRIGGER lodge_access_scope_guard BEFORE INSERT OR UPDATE ON access_key_authorities
FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_access_configuration_scope();
CREATE TRIGGER lodge_access_scope_guard BEFORE INSERT OR UPDATE ON access_principal_links
FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_access_configuration_scope();
CREATE TRIGGER lodge_access_scope_guard BEFORE INSERT OR UPDATE ON access_work
FOR EACH ROW EXECUTE FUNCTION lodge_private.validate_access_configuration_scope();
REVOKE ALL ON FUNCTION lodge_private.validate_access_configuration_scope() FROM PUBLIC;
