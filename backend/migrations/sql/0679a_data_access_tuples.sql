CREATE SCHEMA lodge_private;
REVOKE ALL ON SCHEMA lodge_private FROM PUBLIC;

CREATE FUNCTION lodge_has_access_principal() RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(current_setting('lodge.principal_kind', true)
                    IN ('user', 'service_account', 'public_app', 'guest'), false)
       AND NULLIF(btrim(current_setting('lodge.principal_id', true)), '') IS NOT NULL
$fn$;
REVOKE ALL ON FUNCTION lodge_has_access_principal() FROM PUBLIC;

CREATE TABLE access_dimensions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('scope', 'marking')),
    key text NOT NULL CHECK (length(btrim(key)) > 0),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (project_id, key)
);

CREATE TABLE access_keys (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    dimension_id uuid NOT NULL REFERENCES access_dimensions(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    value text NOT NULL CHECK (length(btrim(value)) > 0),
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dimension_id, value)
);

CREATE TABLE access_tuples (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    scope_requirements jsonb NOT NULL DEFAULT '[]'::jsonb,
    markings uuid[] NOT NULL DEFAULT '{}',
    fingerprint text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (jsonb_typeof(scope_requirements) = 'array'),
    CHECK (array_position(markings, NULL) IS NULL),
    CHECK (scope_requirements <> '[]'::jsonb OR cardinality(markings) > 0),
    UNIQUE (project_id, fingerprint),
    UNIQUE (id, project_id)
);

CREATE TABLE access_principal_grants (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    principal_kind text NOT NULL CHECK (
        principal_kind IN ('user', 'service_account', 'public_app', 'guest')
    ),
    principal_id text NOT NULL CHECK (length(btrim(principal_id)) > 0),
    dimension_id uuid REFERENCES access_dimensions(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    key_id uuid REFERENCES access_keys(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED,
    source_kind text NOT NULL CHECK (
        source_kind IN ('direct', 'role', 'group', 'claim', 'relationship')
    ),
    source_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((dimension_id IS NULL) <> (key_id IS NULL)),
    UNIQUE NULLS NOT DISTINCT (
        project_id, principal_kind, principal_id, dimension_id, key_id, source_kind, source_id
    )
);
CREATE INDEX ix_access_principal_grants_principal
    ON access_principal_grants(project_id, principal_kind, principal_id);

CREATE TABLE principal_visible_tuples (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    principal_kind text NOT NULL,
    principal_id text NOT NULL,
    tuple_id uuid NOT NULL,
    PRIMARY KEY (principal_kind, principal_id, tuple_id),
    FOREIGN KEY (tuple_id, project_id) REFERENCES access_tuples(id, project_id) ON DELETE CASCADE
);
CREATE INDEX ix_principal_visible_tuples_tuple ON principal_visible_tuples(tuple_id);

CREATE FUNCTION lodge_access_validate() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid;
    dimension access_dimensions%ROWTYPE;
    requirement jsonb;
    key_value uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.project_id::text, 1963));
    IF TG_OP = 'UPDATE' AND (
        NEW.id IS DISTINCT FROM OLD.id OR NEW.project_id IS DISTINCT FROM OLD.project_id
        OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
    ) THEN
        RAISE EXCEPTION 'access configuration identity is immutable' USING ERRCODE = '23514';
    END IF;
    SELECT p.tenant_id INTO STRICT tenant FROM public.projects p WHERE p.id = NEW.project_id;
    IF NEW.tenant_id IS DISTINCT FROM tenant THEN
        RAISE EXCEPTION 'access configuration must belong to its project tenant'
            USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'access_dimensions' THEN
        IF TG_OP = 'UPDATE' AND (NEW.kind <> OLD.kind OR NEW.key <> OLD.key) THEN
            RAISE EXCEPTION 'access dimension identity is immutable' USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_keys' THEN
        IF TG_OP = 'UPDATE' AND (
            NEW.dimension_id <> OLD.dimension_id OR NEW.value <> OLD.value
        ) THEN
            RAISE EXCEPTION 'access key identity is immutable' USING ERRCODE = '23514';
        END IF;
        SELECT * INTO STRICT dimension FROM public.access_dimensions WHERE id = NEW.dimension_id;
        IF dimension.project_id <> NEW.project_id THEN
            RAISE EXCEPTION 'access key must belong to its dimension project'
                USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_tuples' THEN
        IF TG_OP = 'UPDATE' THEN
            RAISE EXCEPTION 'access tuples are immutable' USING ERRCODE = '23514';
        END IF;
        IF jsonb_typeof(NEW.scope_requirements) <> 'array' THEN
            RAISE EXCEPTION 'scope requirements must be an array' USING ERRCODE = '23514';
        END IF;
        FOR requirement IN SELECT value FROM jsonb_array_elements(NEW.scope_requirements) LOOP
            IF jsonb_typeof(requirement) <> 'object'
               OR NOT (requirement ? 'dimension_id' AND requirement ? 'acceptable_keys')
               OR jsonb_typeof(requirement->'acceptable_keys') <> 'array'
               OR (SELECT count(*) FROM jsonb_object_keys(requirement)) <> 2 THEN
                RAISE EXCEPTION 'invalid access scope requirement' USING ERRCODE = '23514';
            END IF;
            SELECT * INTO STRICT dimension FROM public.access_dimensions
                WHERE id = (requirement->>'dimension_id')::uuid;
            IF dimension.project_id <> NEW.project_id OR dimension.kind <> 'scope' THEN
                RAISE EXCEPTION 'invalid scope dimension' USING ERRCODE = '23514';
            END IF;
            FOR key_value IN
                SELECT value::uuid FROM jsonb_array_elements_text(requirement->'acceptable_keys')
            LOOP
                IF key_value IS NULL OR NOT EXISTS (
                    SELECT 1 FROM public.access_keys k
                    WHERE k.id = key_value AND k.dimension_id = dimension.id
                ) THEN
                    RAISE EXCEPTION 'scope key does not belong to its dimension'
                        USING ERRCODE = '23514';
                END IF;
            END LOOP;
        END LOOP;
        IF EXISTS (
            SELECT 1 FROM unnest(NEW.markings) m(id)
            LEFT JOIN public.access_keys k ON k.id = m.id
            LEFT JOIN public.access_dimensions d ON d.id = k.dimension_id
            WHERE k.id IS NULL OR d.kind <> 'marking' OR d.project_id <> NEW.project_id
        ) THEN
            RAISE EXCEPTION 'invalid marking clearance requirement' USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'access_principal_grants' THEN
        IF NEW.dimension_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.access_dimensions d
            WHERE d.id = NEW.dimension_id AND d.project_id = NEW.project_id AND d.kind = 'scope'
        ) THEN
            RAISE EXCEPTION 'whole-dimension grants require a scope dimension in the project'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.key_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.access_keys k WHERE k.id = NEW.key_id AND k.project_id = NEW.project_id
        ) THEN
            RAISE EXCEPTION 'grant key must belong to the project' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_private.tuple_allows(
    p_project uuid, p_scopes jsonb, p_markings uuid[], p_kind text, p_id text
) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT true
      AND NOT EXISTS (
          SELECT 1 FROM jsonb_array_elements(p_scopes) r(value)
          WHERE jsonb_array_length(r.value->'acceptable_keys') = 0 OR NOT EXISTS (
              SELECT 1 FROM public.access_principal_grants g
              WHERE g.project_id = p_project AND g.principal_kind = p_kind AND g.principal_id = p_id
                AND (
                    g.dimension_id = (r.value->>'dimension_id')::uuid
                    OR g.key_id = ANY(ARRAY(
                        SELECT value::uuid
                        FROM jsonb_array_elements_text(r.value->'acceptable_keys')
                    ))
                )
          )
      )
      AND NOT EXISTS (
          SELECT 1 FROM unnest(p_markings) m(id)
          WHERE NOT EXISTS (
              SELECT 1 FROM public.access_principal_grants g
              WHERE g.project_id = p_project AND g.principal_kind = p_kind
                AND g.principal_id = p_id AND g.key_id = m.id
          )
      );
$fn$;
REVOKE ALL ON FUNCTION lodge_private.tuple_allows(uuid, jsonb, uuid[], text, text) FROM PUBLIC;

CREATE FUNCTION lodge_refresh_access_visibility(p_project uuid, p_kind text, p_id text)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    -- Serializes grant replacements and tuple creation for a project. The lock
    -- lives for the whole transaction, so a concurrent revocation cannot leave
    -- a stale visibility row behind after either transaction commits.
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    DELETE FROM public.principal_visible_tuples
        WHERE project_id = p_project AND principal_kind = p_kind AND principal_id = p_id;
    INSERT INTO public.principal_visible_tuples
        (tenant_id, project_id, principal_kind, principal_id, tuple_id)
    SELECT t.tenant_id, t.project_id, p_kind, p_id, t.id
    FROM public.access_tuples t
    WHERE t.project_id = p_project
      AND lodge_private.tuple_allows(
          p_project, t.scope_requirements, t.markings, p_kind, p_id
      );
END
$fn$;

CREATE FUNCTION lodge_access_changed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    INSERT INTO public.principal_visible_tuples
        (tenant_id, project_id, principal_kind, principal_id, tuple_id)
    SELECT NEW.tenant_id, NEW.project_id, p.principal_kind, p.principal_id, NEW.id
    FROM (SELECT DISTINCT principal_kind, principal_id FROM public.access_principal_grants
          WHERE project_id = NEW.project_id) p
    WHERE lodge_private.tuple_allows(
        NEW.project_id, NEW.scope_requirements, NEW.markings, p.principal_kind, p.principal_id
    );
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_access_grants_changed() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    principal record;
    query text;
BEGIN
    query := CASE TG_OP
        WHEN 'INSERT' THEN 'SELECT DISTINCT project_id, principal_kind, principal_id FROM new_grants'
        WHEN 'DELETE' THEN 'SELECT DISTINCT project_id, principal_kind, principal_id FROM old_grants'
        ELSE 'SELECT project_id, principal_kind, principal_id FROM new_grants UNION '
             'SELECT project_id, principal_kind, principal_id FROM old_grants'
    END;
    FOR principal IN EXECUTE query LOOP
        PERFORM public.lodge_refresh_access_visibility(
            principal.project_id, principal.principal_kind, principal.principal_id
        );
    END LOOP;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_intern_access_tuple(p_project uuid, p_scopes jsonb, p_markings uuid[])
RETURNS uuid LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    scopes jsonb;
    markings uuid[];
    tuple_fingerprint text;
    tuple_id uuid;
BEGIN
    IF p_scopes IS NULL OR jsonb_typeof(p_scopes) <> 'array' OR p_markings IS NULL
       OR array_position(p_markings, NULL) IS NOT NULL THEN
        RAISE EXCEPTION 'access requirements cannot be null or malformed' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (
        SELECT 1 FROM jsonb_array_elements(p_scopes) requirement
        WHERE jsonb_typeof(requirement) <> 'object'
           OR NOT (requirement ? 'dimension_id' AND requirement ? 'acceptable_keys')
           OR jsonb_typeof(requirement->'dimension_id') <> 'string'
           OR jsonb_typeof(requirement->'acceptable_keys') <> 'array'
           OR (SELECT count(*) FROM jsonb_object_keys(requirement)) <> 2
    ) THEN
        RAISE EXCEPTION 'invalid access scope requirement' USING ERRCODE = '23514';
    END IF;
    SELECT coalesce(jsonb_agg(requirement ORDER BY requirement::text), '[]'::jsonb) INTO scopes
    FROM (
        SELECT DISTINCT jsonb_build_object(
            'dimension_id', value->>'dimension_id',
            'acceptable_keys', (
                SELECT coalesce(jsonb_agg(key ORDER BY key), '[]'::jsonb)
                FROM (SELECT DISTINCT item::uuid AS key
                      FROM jsonb_array_elements_text(value->'acceptable_keys') item) keys
            )
        ) AS requirement
        FROM jsonb_array_elements(p_scopes)
    ) normalized;
    SELECT ARRAY(SELECT DISTINCT m FROM unnest(p_markings) m ORDER BY m) INTO markings;
    IF scopes = '[]'::jsonb AND cardinality(markings) = 0 THEN
        RETURN NULL;
    END IF;
    tuple_fingerprint := encode(sha256(convert_to(
        jsonb_build_object('scopes', scopes, 'markings', markings)::text, 'UTF8'
    )), 'hex');
    SELECT t.id INTO tuple_id FROM public.access_tuples t
    WHERE t.project_id = p_project AND t.fingerprint = tuple_fingerprint;
    IF tuple_id IS NOT NULL THEN
        RETURN tuple_id;
    END IF;
    LOCK TABLE public.access_tuples IN ROW EXCLUSIVE MODE;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE schemaname = 'public'
          AND tablename = 'entities' AND policyname = 'lodge_record_access'
          AND (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.entities'::regclass)
    ) THEN
        RAISE EXCEPTION 'record enforcement is not active' USING ERRCODE = '42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    INSERT INTO public.access_tuples(tenant_id, project_id, scope_requirements, markings, fingerprint)
    SELECT tenant_id, p_project, scopes, markings, tuple_fingerprint
    FROM public.projects WHERE id = p_project
    ON CONFLICT (project_id, fingerprint) DO NOTHING
    RETURNING id INTO tuple_id;
    IF tuple_id IS NULL THEN
        SELECT t.id INTO STRICT tuple_id FROM public.access_tuples t
        WHERE t.project_id = p_project AND t.fingerprint = tuple_fingerprint;
    END IF;
    RETURN tuple_id;
END
$fn$;

DO $block$
DECLARE
    relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'access_dimensions', 'access_keys', 'access_tuples', 'access_principal_grants'
    ] LOOP
        EXECUTE format('CREATE TRIGGER lodge_access_validate BEFORE INSERT OR UPDATE ON %I '
                       'FOR EACH ROW EXECUTE FUNCTION public.lodge_access_validate()', relation);
    END LOOP;
    CREATE TRIGGER lodge_access_tuple_changed AFTER INSERT ON access_tuples
        FOR EACH ROW EXECUTE FUNCTION lodge_access_changed();
    CREATE TRIGGER lodge_access_grants_inserted AFTER INSERT ON access_principal_grants
        REFERENCING NEW TABLE AS new_grants
        FOR EACH STATEMENT EXECUTE FUNCTION lodge_access_grants_changed();
    CREATE TRIGGER lodge_access_grants_updated AFTER UPDATE ON access_principal_grants
        REFERENCING OLD TABLE AS old_grants NEW TABLE AS new_grants
        FOR EACH STATEMENT EXECUTE FUNCTION lodge_access_grants_changed();
    CREATE TRIGGER lodge_access_grants_deleted AFTER DELETE ON access_principal_grants
        REFERENCING OLD TABLE AS old_grants
        FOR EACH STATEMENT EXECUTE FUNCTION lodge_access_grants_changed();
    FOREACH relation IN ARRAY ARRAY[
        'access_dimensions', 'access_keys', 'access_tuples', 'access_principal_grants',
        'principal_visible_tuples'
    ] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', relation);
        -- Runtime provisioning grants table privileges globally. Restrictive
        -- write policies retain owner-only mutation even after reprovisioning.
        EXECUTE format('CREATE POLICY lodge_access_no_insert ON %I AS RESTRICTIVE '
                       'FOR INSERT WITH CHECK (false)', relation);
        EXECUTE format('CREATE POLICY lodge_access_no_update ON %I AS RESTRICTIVE '
                       'FOR UPDATE USING (false) WITH CHECK (false)', relation);
        EXECUTE format('CREATE POLICY lodge_access_no_delete ON %I AS RESTRICTIVE '
                       'FOR DELETE USING (false)', relation);
        IF relation <> 'principal_visible_tuples' THEN
            EXECUTE format('CREATE POLICY lodge_access_private ON %I AS RESTRICTIVE '
                           'FOR SELECT USING (false)', relation);
        END IF;
    END LOOP;
END
$block$;

CREATE POLICY lodge_access_self ON principal_visible_tuples AS RESTRICTIVE FOR SELECT USING (
    principal_kind = (SELECT current_setting('lodge.principal_kind', true))
    AND principal_id = (SELECT current_setting('lodge.principal_id', true))
    AND (tenant_id IS NOT DISTINCT FROM
        (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
        OR (tenant_id IS NULL AND project_id = ANY(ARRAY(
            SELECT id FROM public.projects WHERE tenant_id IS NULL
        ))))
);

-- Frozen tenant policies for the configuration and visibility tables.
ALTER TABLE access_dimensions ALTER COLUMN tenant_id SET DEFAULT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
ALTER TABLE access_dimensions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lodge_tenant_isolation ON access_dimensions;
DROP POLICY IF EXISTS lodge_tenant_read_open ON access_dimensions;
DROP POLICY IF EXISTS lodge_tenant_insert ON access_dimensions;
DROP POLICY IF EXISTS lodge_tenant_update ON access_dimensions;
DROP POLICY IF EXISTS lodge_tenant_delete ON access_dimensions;
CREATE POLICY lodge_tenant_isolation ON access_dimensions AS PERMISSIVE FOR ALL USING ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL)))) WITH CHECK ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL))));
ALTER TABLE access_keys ALTER COLUMN tenant_id SET DEFAULT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
ALTER TABLE access_keys ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lodge_tenant_isolation ON access_keys;
DROP POLICY IF EXISTS lodge_tenant_read_open ON access_keys;
DROP POLICY IF EXISTS lodge_tenant_insert ON access_keys;
DROP POLICY IF EXISTS lodge_tenant_update ON access_keys;
DROP POLICY IF EXISTS lodge_tenant_delete ON access_keys;
CREATE POLICY lodge_tenant_isolation ON access_keys AS PERMISSIVE FOR ALL USING ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL)))) WITH CHECK ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL))));
ALTER TABLE access_tuples ALTER COLUMN tenant_id SET DEFAULT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
ALTER TABLE access_tuples ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lodge_tenant_isolation ON access_tuples;
DROP POLICY IF EXISTS lodge_tenant_read_open ON access_tuples;
DROP POLICY IF EXISTS lodge_tenant_insert ON access_tuples;
DROP POLICY IF EXISTS lodge_tenant_update ON access_tuples;
DROP POLICY IF EXISTS lodge_tenant_delete ON access_tuples;
CREATE POLICY lodge_tenant_isolation ON access_tuples AS PERMISSIVE FOR ALL USING ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL)))) WITH CHECK ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL))));
ALTER TABLE access_principal_grants ALTER COLUMN tenant_id SET DEFAULT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
ALTER TABLE access_principal_grants ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lodge_tenant_isolation ON access_principal_grants;
DROP POLICY IF EXISTS lodge_tenant_read_open ON access_principal_grants;
DROP POLICY IF EXISTS lodge_tenant_insert ON access_principal_grants;
DROP POLICY IF EXISTS lodge_tenant_update ON access_principal_grants;
DROP POLICY IF EXISTS lodge_tenant_delete ON access_principal_grants;
CREATE POLICY lodge_tenant_isolation ON access_principal_grants AS PERMISSIVE FOR ALL USING ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL)))) WITH CHECK ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL))));
ALTER TABLE principal_visible_tuples ALTER COLUMN tenant_id SET DEFAULT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
ALTER TABLE principal_visible_tuples ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS lodge_tenant_isolation ON principal_visible_tuples;
DROP POLICY IF EXISTS lodge_tenant_read_open ON principal_visible_tuples;
DROP POLICY IF EXISTS lodge_tenant_insert ON principal_visible_tuples;
DROP POLICY IF EXISTS lodge_tenant_update ON principal_visible_tuples;
DROP POLICY IF EXISTS lodge_tenant_delete ON principal_visible_tuples;
CREATE POLICY lodge_tenant_isolation ON principal_visible_tuples AS PERMISSIVE FOR ALL USING ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL)))) WITH CHECK ((SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '') OR tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR (tenant_id IS NULL AND project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = (SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid) OR owned.tenant_id IS NULL))));
