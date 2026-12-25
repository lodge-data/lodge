-- Protected values are physically absent from the ordinary JSON column.
CREATE TABLE entity_restricted_properties (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    entity_id uuid REFERENCES entities(id) ON DELETE CASCADE,
    relationship_id uuid REFERENCES entity_relationships(id) ON DELETE CASCADE,
    property_name text NOT NULL CHECK (length(property_name) > 0),
    value jsonb NOT NULL,
    access_tuple_id uuid NOT NULL REFERENCES access_tuples(id),
    CHECK (num_nonnulls(entity_id, relationship_id) = 1),
    UNIQUE NULLS NOT DISTINCT (entity_id, relationship_id, property_name)
);
CREATE INDEX ix_entity_restricted_properties_access ON entity_restricted_properties(access_tuple_id);
CREATE INDEX ix_entity_restricted_properties_project ON entity_restricted_properties(project_id);
ALTER TABLE entity_restricted_properties ENABLE ROW LEVEL SECURITY;
CREATE POLICY lodge_property_tenant ON entity_restricted_properties AS PERMISSIVE FOR ALL
USING (tenant_id IS NULL OR tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid);
CREATE POLICY lodge_property_read ON entity_restricted_properties AS RESTRICTIVE FOR SELECT USING (
    (SELECT lodge_has_access_principal()) AND
    access_tuple_id = ANY (ARRAY(SELECT tuple_id FROM principal_visible_tuples)) AND
    (EXISTS (SELECT 1 FROM entities e WHERE e.id = entity_id)
     OR EXISTS (SELECT 1 FROM entity_relationships r WHERE r.id = relationship_id))
);
CREATE POLICY lodge_property_no_insert ON entity_restricted_properties AS RESTRICTIVE FOR INSERT WITH CHECK (false);
CREATE POLICY lodge_property_no_update ON entity_restricted_properties AS RESTRICTIVE FOR UPDATE USING (false) WITH CHECK (false);
CREATE POLICY lodge_property_no_delete ON entity_restricted_properties AS RESTRICTIVE FOR DELETE USING (false);

CREATE TABLE lodge_private.property_rule_contributions (
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    target_kind text NOT NULL CHECK (target_kind IN ('entity', 'relationship', 'datatable')),
    target_id uuid NOT NULL,
    property_name text NOT NULL CHECK (length(property_name) > 0),
    rule_id uuid NOT NULL,
    tuple_id uuid NOT NULL,
    PRIMARY KEY (project_id, target_kind, target_id, property_name, rule_id),
    FOREIGN KEY (tuple_id, project_id) REFERENCES access_tuples(id, project_id)
);
CREATE INDEX ix_property_rule_source ON lodge_private.property_rule_contributions(project_id, rule_id);

-- This invoker function never bypasses either the value policy or its parent.
CREATE FUNCTION lodge_readable_properties(p_kind text, p_id uuid, p_base jsonb)
RETURNS jsonb LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT coalesce(p_base, '{}'::jsonb) || coalesce(jsonb_object_agg(property_name, value), '{}'::jsonb)
    FROM public.entity_restricted_properties
    WHERE property_name <> '__lodge_context_summary__' AND
        ((p_kind = 'entity' AND entity_id = p_id)
        OR (p_kind = 'relationship' AND relationship_id = p_id))
$fn$;

CREATE FUNCTION lodge_readable_properties(p_kind text, p_id uuid, p_base json)
RETURNS jsonb LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT public.lodge_readable_properties(p_kind, p_id, p_base::jsonb)
$fn$;

CREATE FUNCTION lodge_private.project_property_values(p_project uuid, p_kind text, p_id uuid)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    target_table text := CASE p_kind WHEN 'entity' THEN 'entities' WHEN 'relationship' THEN 'entity_relationships' END;
    root_properties jsonb;
    final_properties jsonb;
    protected record;
    required uuid;
    logical_id uuid;
    all_required uuid;
    root_summary text;
    final_summary text;
    released text[] := '{}';
BEGIN
    SELECT coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id = p_project AND asset_kind = p_kind AND asset_id = p_id), p_id) INTO logical_id;
    SELECT public.lodge_combine_access_tuples(p_project, array_agg(tuple_id)) INTO all_required
    FROM lodge_private.property_rule_contributions WHERE project_id = p_project
      AND target_kind = p_kind AND target_id = logical_id;
    IF target_table IS NULL THEN RETURN; END IF;
    EXECUTE format('SELECT properties::jsonb FROM public.%I WHERE project_id = $1 AND id = $2 FOR UPDATE', target_table)
        INTO root_properties USING p_project, p_id;
    IF root_properties IS NULL THEN RETURN; END IF;
    final_properties := root_properties;
    FOR protected IN
        SELECT property_name, value FROM public.entity_restricted_properties
        WHERE project_id = p_project AND (entity_id = p_id OR relationship_id = p_id)
          AND property_name <> '__lodge_context_summary__'
        UNION SELECT property_name, NULL::jsonb FROM lodge_private.property_rule_contributions
        WHERE project_id = p_project AND target_kind = p_kind AND target_id = logical_id
    LOOP
        SELECT public.lodge_combine_access_tuples(p_project, array_agg(tuple_id)) INTO required
        FROM lodge_private.property_rule_contributions
        WHERE project_id = p_project AND target_kind = p_kind AND target_id = logical_id
          AND property_name = protected.property_name;
        IF required IS NULL THEN
            IF protected.value IS NOT NULL THEN
                final_properties := jsonb_build_object(protected.property_name, protected.value) || final_properties;
                released := array_append(released,protected.property_name);
            END IF;
        ELSIF root_properties ? protected.property_name OR protected.value IS NOT NULL THEN
            INSERT INTO public.entity_restricted_properties(project_id, tenant_id, entity_id,
                relationship_id, property_name, value, access_tuple_id)
            SELECT p.id, p.tenant_id, CASE WHEN p_kind = 'entity' THEN p_id END,
                CASE WHEN p_kind = 'relationship' THEN p_id END, protected.property_name,
                coalesce(root_properties->protected.property_name, protected.value), required
            FROM public.projects p WHERE p.id = p_project
            ON CONFLICT (entity_id, relationship_id, property_name) DO UPDATE
                SET value = EXCLUDED.value, access_tuple_id = EXCLUDED.access_tuple_id
                WHERE (entity_restricted_properties.value, entity_restricted_properties.access_tuple_id)
                    IS DISTINCT FROM (EXCLUDED.value, EXCLUDED.access_tuple_id);
            final_properties := final_properties - protected.property_name;
        END IF;
    END LOOP;
    IF p_kind = 'entity' THEN
        SELECT context_summary INTO root_summary FROM public.entities WHERE id = p_id;
        final_summary := root_summary;
        IF all_required IS NOT NULL THEN
            IF root_summary <> '' THEN
                INSERT INTO public.entity_restricted_properties(project_id, tenant_id, entity_id,
                    property_name, value, access_tuple_id)
                SELECT p_project, tenant_id, p_id, '__lodge_context_summary__', to_jsonb(root_summary), all_required
                FROM public.projects WHERE id = p_project
                ON CONFLICT (entity_id, relationship_id, property_name) DO UPDATE
                    SET value = EXCLUDED.value, access_tuple_id = EXCLUDED.access_tuple_id;
            ELSE
                UPDATE public.entity_restricted_properties SET access_tuple_id = all_required
                WHERE entity_id = p_id AND property_name = '__lodge_context_summary__'
                  AND access_tuple_id IS DISTINCT FROM all_required;
            END IF;
            final_summary := '';
        ELSE
            SELECT value #>> '{}' INTO final_summary FROM public.entity_restricted_properties
            WHERE entity_id = p_id AND property_name = '__lodge_context_summary__';
            final_summary := coalesce(final_summary, root_summary);
            released := array_append(released,'__lodge_context_summary__');
        END IF;
        IF final_summary IS DISTINCT FROM root_summary THEN
            UPDATE public.entities SET context_summary = final_summary WHERE id = p_id;
        END IF;
    END IF;
    IF final_properties IS DISTINCT FROM root_properties THEN
        EXECUTE format('UPDATE public.%I SET properties = $3 WHERE project_id = $1 AND id = $2', target_table)
            USING p_project, p_id, final_properties;
    END IF;
    DELETE FROM public.entity_restricted_properties WHERE project_id=p_project
        AND (entity_id=p_id OR relationship_id=p_id) AND property_name=ANY(released);
END
$fn$;

CREATE FUNCTION lodge_private.protect_property_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    protected record;
BEGIN
    FOR protected IN
        SELECT property_name, access_tuple_id FROM public.entity_restricted_properties
        WHERE project_id = NEW.project_id AND (entity_id = NEW.id OR relationship_id = NEW.id)
    LOOP
        IF NOT ((NEW.properties::jsonb) ? protected.property_name) THEN CONTINUE; END IF;
        IF NOT EXISTS (SELECT 1 FROM lodge_private.property_rule_contributions c
            WHERE c.project_id=NEW.project_id AND c.target_kind=CASE TG_TABLE_NAME WHEN 'entities' THEN 'entity' ELSE 'relationship' END
              AND c.property_name=protected.property_name
              AND c.target_id=lodge_private.logical_access_target(NEW.project_id,c.target_kind,NEW.id)) THEN
            CONTINUE;
        END IF;
        IF NOT lodge_private.history_caller_can_read(NEW.project_id, NEW.tenant_id, protected.access_tuple_id) THEN
            RAISE EXCEPTION 'not permitted to change this property' USING ERRCODE = '42501';
        END IF;
        UPDATE public.entity_restricted_properties SET value = (NEW.properties::jsonb)->protected.property_name
        WHERE project_id = NEW.project_id AND (entity_id = NEW.id OR relationship_id = NEW.id)
          AND property_name = protected.property_name AND value IS DISTINCT FROM (NEW.properties::jsonb)->protected.property_name;
        NEW.properties := (NEW.properties::jsonb) - protected.property_name;
    END LOOP;
    IF TG_TABLE_NAME = 'entities' THEN
      IF NEW.context_summary <> '' THEN
        SELECT access_tuple_id INTO protected FROM public.entity_restricted_properties
        WHERE entity_id = NEW.id AND property_name = '__lodge_context_summary__';
        IF FOUND AND EXISTS (SELECT 1 FROM lodge_private.property_rule_contributions c
            WHERE c.project_id=NEW.project_id AND c.target_kind='entity'
              AND c.target_id=lodge_private.logical_access_target(NEW.project_id,'entity',NEW.id)) THEN
            IF NOT lodge_private.history_caller_can_read(NEW.project_id, NEW.tenant_id, protected.access_tuple_id) THEN
                RAISE EXCEPTION 'not permitted to change this summary' USING ERRCODE = '42501';
            END IF;
            UPDATE public.entity_restricted_properties SET value = to_jsonb(NEW.context_summary)
            WHERE entity_id = NEW.id AND property_name = '__lodge_context_summary__'
              AND value IS DISTINCT FROM to_jsonb(NEW.context_summary);
            NEW.context_summary := '';
        END IF;
    END IF;
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER aa_lodge_protect_property_write BEFORE UPDATE OF properties, context_summary ON entities
FOR EACH ROW EXECUTE FUNCTION lodge_private.protect_property_write();
CREATE TRIGGER aa_lodge_protect_property_write BEFORE UPDATE OF properties ON entity_relationships
FOR EACH ROW EXECUTE FUNCTION lodge_private.protect_property_write();
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;

CREATE TABLE access_column_requirements (
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    datatable_id uuid NOT NULL REFERENCES data_tables(id) ON DELETE CASCADE,
    column_name text NOT NULL CHECK (column_name = lower(column_name)),
    access_tuple_id uuid NOT NULL REFERENCES access_tuples(id),
    PRIMARY KEY (project_id, datatable_id, column_name)
);
ALTER TABLE access_column_requirements ENABLE ROW LEVEL SECURITY;
CREATE POLICY lodge_column_tenant ON access_column_requirements AS PERMISSIVE FOR SELECT
USING (tenant_id IS NULL OR tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid);
CREATE POLICY lodge_column_no_write ON access_column_requirements AS RESTRICTIVE FOR ALL
USING (true) WITH CHECK (false);
CREATE POLICY lodge_column_no_delete ON access_column_requirements AS RESTRICTIVE FOR DELETE USING (false);

CREATE FUNCTION lodge_private.refresh_property_projection(p_project uuid, p_kind text, p_id uuid)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    instance uuid;
    combined uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    SELECT public.lodge_combine_access_tuples(p_project, array_agg(tuple_id)) INTO combined
    FROM lodge_private.property_rule_contributions
    WHERE project_id = p_project AND target_kind = p_kind AND target_id = p_id;
    FOR instance IN
        SELECT asset_id FROM lodge_private.asset_access_instances
        WHERE project_id = p_project AND asset_kind = p_kind AND logical_asset_id = p_id
        UNION SELECT p_id
    LOOP
        IF p_kind = 'datatable' THEN
            DELETE FROM public.access_column_requirements WHERE project_id = p_project AND datatable_id = instance;
            INSERT INTO public.access_column_requirements(tenant_id, project_id, datatable_id, column_name, access_tuple_id)
            SELECT p.tenant_id, p.id, instance, r.property_name,
                public.lodge_combine_access_tuples(p_project, array_agg(r.tuple_id))
            FROM lodge_private.property_rule_contributions r JOIN public.projects p ON p.id = r.project_id
            WHERE r.project_id = p_project AND r.target_kind = p_kind AND r.target_id = p_id
              AND EXISTS (SELECT 1 FROM public.data_tables WHERE id = instance AND project_id = p_project)
            GROUP BY p.tenant_id, p.id, r.property_name;
        ELSE
            PERFORM lodge_private.project_property_values(p_project, p_kind, instance);
        END IF;
        -- Existing payloads may contain this field even when the current value was
        -- deleted. History retains this requirement after rule withdrawal.
        IF combined IS NOT NULL THEN
            PERFORM lodge_private.refresh_history_access(p_kind, instance, p_payload_extra => ARRAY[combined]);
        END IF;
    END LOOP;
END
$fn$;

-- Content mirrors can mix several properties. An uncleared viewer cannot read
-- any mirror of a protected record. The base record remains visible. A caller
-- with no tenant setting is denied across every tenant.
CREATE FUNCTION lodge_property_hidden_entities() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT DISTINCT coalesce(i.asset_id, r.target_id) FROM lodge_private.property_rule_contributions r
    LEFT JOIN lodge_private.asset_access_instances i ON i.project_id = r.project_id
        AND i.asset_kind = r.target_kind AND i.logical_asset_id = r.target_id
    JOIN public.projects p ON p.id = r.project_id
    WHERE r.target_kind = 'entity'
      AND (NULLIF(current_setting('lodge.tenant_id', true), '') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
      AND NOT EXISTS (SELECT 1 FROM public.principal_visible_tuples v WHERE v.tuple_id = r.tuple_id
        AND v.principal_kind = current_setting('lodge.principal_kind', true)
        AND v.principal_id = current_setting('lodge.principal_id', true))
$fn$;
REVOKE ALL ON FUNCTION lodge_property_hidden_entities() FROM PUBLIC;
CREATE FUNCTION lodge_property_hidden_relationships() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT DISTINCT coalesce(i.asset_id, r.target_id) FROM lodge_private.property_rule_contributions r
    LEFT JOIN lodge_private.asset_access_instances i ON i.project_id = r.project_id
        AND i.asset_kind = r.target_kind AND i.logical_asset_id = r.target_id
    JOIN public.projects p ON p.id = r.project_id
    WHERE r.target_kind = 'relationship'
      AND (NULLIF(current_setting('lodge.tenant_id', true), '') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)
      AND NOT EXISTS (SELECT 1 FROM public.principal_visible_tuples v WHERE v.tuple_id = r.tuple_id
        AND v.principal_kind = current_setting('lodge.principal_kind', true)
        AND v.principal_id = current_setting('lodge.principal_id', true))
$fn$;
REVOKE ALL ON FUNCTION lodge_property_hidden_relationships() FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;

CREATE FUNCTION lodge_private.inherit_branch_property_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    logical_id uuid;
    source record;
    copy record;
BEGIN
    IF NEW.resource_kind NOT IN ('entity', 'relationship', 'datatable') OR NEW.change_type = 'deleted'
       OR NEW.resource_id = NEW.logical_resource_id THEN RETURN NULL; END IF;
    SELECT logical_asset_id INTO logical_id FROM lodge_private.asset_access_instances
    WHERE project_id = NEW.project_id AND asset_kind = NEW.resource_kind AND asset_id = NEW.resource_id;
    IF logical_id IS NULL THEN RAISE EXCEPTION 'branch property access family is unresolved' USING ERRCODE = '23514'; END IF;
    -- Restricted fields are copied only from the main-line record this working
    -- copy forks: same project, tenant and logical family, and not itself a copy.
    EXECUTE format('SELECT id, project_id, tenant_id, project_branch_id FROM public.%I WHERE id = $1',
        lodge_private.access_asset_table(NEW.resource_kind)) INTO source USING NEW.logical_resource_id;
    EXECUTE format('SELECT id, tenant_id FROM public.%I WHERE id = $1',
        lodge_private.access_asset_table(NEW.resource_kind)) INTO copy USING NEW.resource_id;
    IF source.id IS NULL OR copy.id IS NULL OR source.project_id IS DISTINCT FROM NEW.project_id
       OR source.project_branch_id IS NOT NULL OR source.tenant_id IS DISTINCT FROM copy.tenant_id
       OR NOT EXISTS (SELECT 1 FROM lodge_private.asset_access_instances i
           WHERE i.project_id = NEW.project_id AND i.asset_kind = NEW.resource_kind
             AND i.asset_id = source.id AND i.logical_asset_id = logical_id) THEN
        RAISE EXCEPTION 'branch property source is not the forked record' USING ERRCODE = '23514';
    END IF;
    IF NEW.resource_kind <> 'datatable' THEN
        INSERT INTO public.entity_restricted_properties(project_id, tenant_id, entity_id, relationship_id,
            property_name, value, access_tuple_id)
        SELECT project_id, tenant_id,
            CASE WHEN NEW.resource_kind = 'entity' THEN NEW.resource_id END,
            CASE WHEN NEW.resource_kind = 'relationship' THEN NEW.resource_id END,
            property_name, value, access_tuple_id FROM public.entity_restricted_properties
        WHERE project_id = NEW.project_id
          AND CASE WHEN NEW.resource_kind = 'entity' THEN entity_id = source.id ELSE relationship_id = source.id END
        ON CONFLICT (entity_id, relationship_id, property_name) DO NOTHING;
    END IF;
    PERFORM lodge_private.refresh_property_projection(NEW.project_id, NEW.resource_kind, logical_id);
    RETURN NULL;
END
$fn$;
CREATE TRIGGER zz_lodge_branch_property_access AFTER INSERT OR UPDATE ON project_branch_changes
FOR EACH ROW EXECUTE FUNCTION lodge_private.inherit_branch_property_access();
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
