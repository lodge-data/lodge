-- Bundled relationships carry the same access requirement as a physical
-- entity_relationships row: the relationship's own requirement combined with
-- the requirement of both endpoints. A bundle row holds one observation per
-- array slot, so the requirement is stored per slot in access_tuple_ids, and
-- the row's access_tuple_id holds the source endpoint's requirement, which
-- every slot shares and row-level security enforces.

-- Relationship-level requirements of relationships that may have no physical
-- row. Keyed by the logical relationship id, like the contributions it mirrors.
CREATE TABLE IF NOT EXISTS lodge_private.bundled_relationship_access (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    relationship_id uuid NOT NULL,
    own_access_tuple_id uuid NOT NULL,
    PRIMARY KEY (project_id, relationship_id)
);

-- Endpoint and relationship changes are applied to bundles once per
-- transaction, at commit, so a transaction that reclassifies every target of
-- a bundle rewrites the bundle once rather than once per target. Rows live only
-- inside their writing transaction.
CREATE UNLOGGED TABLE IF NOT EXISTS lodge_private.bundle_access_queue (
    xid xid8 NOT NULL,
    project_id uuid NOT NULL,
    changed_entity_ids uuid[] NOT NULL DEFAULT '{}',
    inserted_entity_ids uuid[] NOT NULL DEFAULT '{}',
    relationship_ids uuid[] NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS bundle_access_queue_xid ON lodge_private.bundle_access_queue (xid);
CREATE UNLOGGED TABLE IF NOT EXISTS lodge_private.bundle_access_queue_marker (
    xid xid8 PRIMARY KEY
);

-- A project is governed once it has any access requirement. Until then every
-- endpoint and relationship requirement is open and stamping needs no lookups.
CREATE OR REPLACE FUNCTION lodge_access_governed_projects() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT DISTINCT t.project_id FROM public.access_tuples t
    JOIN public.projects p ON p.id = t.project_id
    WHERE p.tenant_id IS NULL
       OR p.tenant_id = NULLIF(current_setting('lodge.tenant_id', true), '')::uuid
$fn$;
REVOKE ALL ON FUNCTION lodge_access_governed_projects() FROM PUBLIC;

-- Per-slot requirement: combine(relationship own, source, target). complete is
-- false when a target endpoint is not (yet) present in the project.
CREATE OR REPLACE FUNCTION lodge_private.bundle_access_slots(
    p_project uuid, p_source_tuple uuid, p_relationships uuid[], p_targets uuid[],
    OUT tuples uuid[], OUT complete boolean
) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF EXISTS (SELECT 1 FROM lodge_private.bundled_relationship_access a WHERE a.project_id = p_project) THEN
        WITH slot AS MATERIALIZED (
            SELECT s.ord, own.own_access_tuple_id AS own, target.access_tuple_id AS target_tuple,
                   target.id IS NOT NULL AS found
            FROM unnest(p_relationships, p_targets) WITH ORDINALITY s(relationship_id, target_id, ord)
            LEFT JOIN lodge_private.asset_access_instances instance
              ON instance.project_id = p_project AND instance.asset_kind = 'relationship'
             AND instance.asset_id = s.relationship_id
            LEFT JOIN lodge_private.bundled_relationship_access own
              ON own.project_id = p_project
             AND own.relationship_id = coalesce(instance.logical_asset_id, s.relationship_id)
            LEFT JOIN public.entities target ON target.id = s.target_id AND target.project_id = p_project
        ), combined AS (
            SELECT c.own, c.target_tuple,
                   public.lodge_combine_access_tuples(p_project, ARRAY[c.own, p_source_tuple, c.target_tuple]) AS tuple
            FROM (SELECT DISTINCT own, target_tuple FROM slot) c
        )
        SELECT CASE WHEN bool_or(c.tuple IS NOT NULL) THEN array_agg(c.tuple ORDER BY s.ord) END,
               coalesce(bool_and(s.found), true)
        INTO tuples, complete
        FROM slot s JOIN combined c
          ON c.own IS NOT DISTINCT FROM s.own AND c.target_tuple IS NOT DISTINCT FROM s.target_tuple;
    ELSE
        WITH slot AS MATERIALIZED (
            SELECT s.ord, target.access_tuple_id AS target_tuple, target.id IS NOT NULL AS found
            FROM unnest(p_targets) WITH ORDINALITY s(target_id, ord)
            LEFT JOIN public.entities target ON target.id = s.target_id AND target.project_id = p_project
        ), combined AS (
            SELECT c.target_tuple,
                   public.lodge_combine_access_tuples(p_project, ARRAY[p_source_tuple, c.target_tuple]) AS tuple
            FROM (SELECT DISTINCT target_tuple FROM slot) c
        )
        SELECT CASE WHEN bool_or(c.tuple IS NOT NULL) THEN array_agg(c.tuple ORDER BY s.ord) END,
               coalesce(bool_and(s.found), true)
        INTO tuples, complete
        FROM slot s JOIN combined c ON c.target_tuple IS NOT DISTINCT FROM s.target_tuple;
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.bundle_access_slots(uuid, uuid, uuid[], uuid[]) FROM PUBLIC;

-- Every write recomputes the stamp; callers cannot supply one. A bundle whose
-- endpoint is missing in a governed project stays unresolved (hidden) until
-- the endpoint arrives and the commit-time restamp resolves it.
CREATE OR REPLACE FUNCTION lodge_private.stamp_bundle_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source_tuple uuid;
    source_found boolean := false;
    slots record;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.access_tuples t WHERE t.project_id = NEW.project_id) THEN
        NEW.access_tuple_id := NULL;
        NEW.access_tuple_ids := NULL;
        NEW.access_resolved := true;
        RETURN NEW;
    END IF;
    SELECT e.access_tuple_id, true INTO source_tuple, source_found
    FROM public.entities e WHERE e.id = NEW.source_entity_id AND e.project_id = NEW.project_id;
    SELECT * INTO slots FROM lodge_private.bundle_access_slots(
        NEW.project_id, source_tuple, NEW.relationship_ids, NEW.target_entity_ids);
    NEW.access_tuple_id := source_tuple;
    NEW.access_tuple_ids := slots.tuples;
    NEW.access_resolved := coalesce(source_found, false) AND slots.complete;
    RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.stamp_bundle_access() FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.queue_bundle_access(
    p_project uuid, p_changed uuid[], p_inserted uuid[], p_relationships uuid[]
) RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO lodge_private.bundle_access_queue
        (xid, project_id, changed_entity_ids, inserted_entity_ids, relationship_ids)
    VALUES (pg_current_xact_id(), p_project, coalesce(p_changed, '{}'),
            coalesce(p_inserted, '{}'), coalesce(p_relationships, '{}'));
    INSERT INTO lodge_private.bundle_access_queue_marker(xid) VALUES (pg_current_xact_id())
    ON CONFLICT DO NOTHING;
$fn$;
REVOKE ALL ON FUNCTION lodge_private.queue_bundle_access(uuid, uuid[], uuid[], uuid[]) FROM PUBLIC;

-- New entities can resolve bundles written before them (the bundle side write
-- commits before the entities of the same materialization), and an entity
-- created with a requirement changes the bundles that already name it.
CREATE OR REPLACE FUNCTION lodge_private.on_entity_insert_bundle_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE batch record;
BEGIN
    FOR batch IN
        SELECT n.project_id,
               array_agg(n.id) FILTER (WHERE n.access_tuple_id IS NOT NULL) AS changed,
               array_agg(n.id) AS inserted
        FROM lodge_new_bundle_endpoints n
        WHERE n.project_id IS NOT NULL
        GROUP BY n.project_id
    LOOP
        IF EXISTS (SELECT 1 FROM public.access_tuples t WHERE t.project_id = batch.project_id)
           AND EXISTS (SELECT 1 FROM public.tabular_relationship_bundles b WHERE b.project_id = batch.project_id) THEN
            PERFORM lodge_private.queue_bundle_access(batch.project_id, batch.changed, batch.inserted, NULL);
        END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.on_entity_insert_bundle_access() FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.on_entity_access_bundle_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NEW.project_id IS NOT NULL THEN
        PERFORM lodge_private.queue_bundle_access(NEW.project_id, ARRAY[NEW.id], NULL, NULL);
    END IF;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.on_entity_access_bundle_change() FROM PUBLIC;

-- Requirement of one bundled relationship for content derived from it (graph
-- projection edges): every observation in the project with both endpoints
-- present, combined, plus the relationship's own requirement.
CREATE OR REPLACE FUNCTION public.lodge_bundled_relationship_requirement(p_project uuid, p_relationship uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    complete_slots integer;
    endpoint_tuples uuid[];
    own uuid;
BEGIN
    -- A caller scoped to one tenant cannot probe another tenant's relationships.
    IF NOT EXISTS (SELECT 1 FROM public.projects p WHERE p.id = p_project
        AND (lodge_private.history_caller_is_privileged()
            OR nullif(current_setting('lodge.tenant_id', true), '') IS NULL
            OR p.tenant_id IS NULL
            OR p.tenant_id = nullif(current_setting('lodge.tenant_id', true), '')::uuid)) THEN
        RAISE EXCEPTION 'invalid or unavailable access parent' USING ERRCODE = '23514';
    END IF;
    SELECT count(*) FILTER (WHERE source.id IS NOT NULL AND target.id IS NOT NULL),
           array_agg(source.access_tuple_id) FILTER (WHERE source.id IS NOT NULL AND target.id IS NOT NULL)
           || array_agg(target.access_tuple_id) FILTER (WHERE source.id IS NOT NULL AND target.id IS NOT NULL)
    INTO complete_slots, endpoint_tuples
    FROM public.tabular_relationship_bundles b
    CROSS JOIN LATERAL unnest(b.relationship_ids, b.target_entity_ids) o(id, target_id)
    LEFT JOIN public.entities source ON source.id = b.source_entity_id AND source.project_id = p_project
    LEFT JOIN public.entities target ON target.id = o.target_id AND target.project_id = p_project
    WHERE b.project_id = p_project AND b.relationship_ids @> ARRAY[p_relationship] AND o.id = p_relationship;
    IF coalesce(complete_slots, 0) = 0 THEN
        RAISE EXCEPTION 'invalid or unavailable access parent' USING ERRCODE = '23514';
    END IF;
    SELECT a.own_access_tuple_id INTO own FROM lodge_private.bundled_relationship_access a
    WHERE a.project_id = p_project
      AND a.relationship_id = lodge_private.logical_access_target(p_project, 'relationship', p_relationship);
    RETURN public.lodge_combine_access_tuples(p_project, array_append(endpoint_tuples, own));
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_bundled_relationship_requirement(uuid, uuid) FROM PUBLIC;

-- Restamp the bundles one transaction's changes reach, in primary-key order,
-- then refresh projection edges derived from the relationships that changed.
CREATE OR REPLACE FUNCTION lodge_private.restamp_bundle_access(
    p_project uuid, p_changed uuid[], p_inserted uuid[], p_relationships uuid[]
) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid;
    touched integer;
    endpoints uuid[] := coalesce(p_changed, '{}') || coalesce(p_inserted, '{}');
    affected uuid[];
BEGIN
    SELECT p.tenant_id INTO tenant FROM public.projects p WHERE p.id = p_project;
    CREATE TEMP TABLE IF NOT EXISTS lodge_bundle_restamp_targets (
        branch_scope_id uuid, bundle_id uuid, PRIMARY KEY (branch_scope_id, bundle_id)
    ) ON COMMIT DROP;
    TRUNCATE lodge_bundle_restamp_targets;
    INSERT INTO lodge_bundle_restamp_targets
    SELECT b.branch_scope_id, b.bundle_id FROM public.tabular_relationship_bundles b
    WHERE cardinality(p_changed) > 0 AND b.project_id = p_project
      AND b.tenant_id IS NOT DISTINCT FROM tenant AND b.source_entity_id = ANY(p_changed)
    UNION
    SELECT b.branch_scope_id, b.bundle_id FROM public.tabular_relationship_bundles b
    WHERE cardinality(p_changed) > 0 AND b.project_id = p_project
      AND b.project_branch_id IS NULL AND b.target_entity_ids && p_changed
    UNION
    SELECT b.branch_scope_id, b.bundle_id FROM public.tabular_relationship_bundles b
    WHERE cardinality(p_changed) > 0 AND b.project_id = p_project
      AND b.project_branch_id IS NOT NULL AND b.target_entity_ids && p_changed
    UNION
    SELECT b.branch_scope_id, b.bundle_id FROM public.tabular_relationship_bundles b
    WHERE cardinality(p_relationships) > 0 AND b.project_id = p_project
      AND b.relationship_ids && p_relationships
    UNION
    SELECT b.branch_scope_id, b.bundle_id FROM public.tabular_relationship_bundles b
    WHERE cardinality(p_inserted) > 0 AND b.project_id = p_project AND NOT b.access_resolved
      AND (b.source_entity_id = ANY(p_inserted) OR b.target_entity_ids && p_inserted);
    PERFORM 1 FROM public.tabular_relationship_bundles b
    JOIN lodge_bundle_restamp_targets t USING (branch_scope_id, bundle_id)
    ORDER BY b.branch_scope_id, b.bundle_id FOR UPDATE OF b;
    UPDATE public.tabular_relationship_bundles b SET access_resolved = b.access_resolved
    FROM lodge_bundle_restamp_targets t
    WHERE b.branch_scope_id = t.branch_scope_id AND b.bundle_id = t.bundle_id;
    GET DIAGNOSTICS touched = ROW_COUNT;
    IF touched = 0 THEN
        RETURN 0;
    END IF;
    SELECT array_agg(DISTINCT o.id) INTO affected
    FROM public.tabular_relationship_bundles b
    JOIN lodge_bundle_restamp_targets t USING (branch_scope_id, bundle_id)
    CROSS JOIN LATERAL unnest(b.relationship_ids, b.target_entity_ids) o(id, target_id)
    WHERE b.source_entity_id = ANY(endpoints) OR o.target_id = ANY(endpoints)
       OR o.id = ANY(coalesce(p_relationships, '{}'));
    IF affected IS NOT NULL THEN
        UPDATE public.network_graph_projection_edges e SET access_tuple_id = e.access_tuple_id
        WHERE e.relationship_id = ANY(affected)
          AND e.projection_id IN (SELECT g.id FROM public.network_graph_projections g WHERE g.project_id = p_project)
          AND NOT EXISTS (SELECT 1 FROM public.entity_relationships r WHERE r.id = e.relationship_id);
    END IF;
    RETURN touched;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.restamp_bundle_access(uuid, uuid[], uuid[], uuid[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.apply_bundle_access_queue() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE batch record;
BEGIN
    FOR batch IN
        WITH queued AS (
            DELETE FROM lodge_private.bundle_access_queue WHERE xid = NEW.xid RETURNING *
        )
        SELECT q.project_id,
               ARRAY(SELECT DISTINCT v FROM queued x, unnest(x.changed_entity_ids) v WHERE x.project_id = q.project_id) AS changed,
               ARRAY(SELECT DISTINCT v FROM queued x, unnest(x.inserted_entity_ids) v WHERE x.project_id = q.project_id) AS inserted,
               ARRAY(SELECT DISTINCT v FROM queued x, unnest(x.relationship_ids) v WHERE x.project_id = q.project_id) AS relationships
        FROM (SELECT DISTINCT project_id FROM queued) q
        ORDER BY q.project_id
    LOOP
        PERFORM lodge_private.restamp_bundle_access(
            batch.project_id, batch.changed, batch.inserted, batch.relationships);
    END LOOP;
    DELETE FROM lodge_private.bundle_access_queue_marker WHERE xid = NEW.xid;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.apply_bundle_access_queue() FROM PUBLIC;

DROP TRIGGER IF EXISTS lodge_apply_bundle_access ON lodge_private.bundle_access_queue_marker;
CREATE CONSTRAINT TRIGGER lodge_apply_bundle_access
AFTER INSERT ON lodge_private.bundle_access_queue_marker
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION lodge_private.apply_bundle_access_queue();

-- Relationship-level requirements reach bundles as well as physical rows.
CREATE OR REPLACE FUNCTION lodge_private.set_bundled_relationship_requirement(
    p_project uuid, p_relationship uuid, p_requirement uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE previous uuid;
BEGIN
    SELECT own_access_tuple_id INTO previous FROM lodge_private.bundled_relationship_access
    WHERE project_id = p_project AND relationship_id = p_relationship;
    IF previous IS NOT DISTINCT FROM p_requirement THEN
        RETURN;
    END IF;
    IF p_requirement IS NULL THEN
        DELETE FROM lodge_private.bundled_relationship_access
        WHERE project_id = p_project AND relationship_id = p_relationship;
    ELSE
        INSERT INTO lodge_private.bundled_relationship_access(project_id, relationship_id, own_access_tuple_id)
        VALUES (p_project, p_relationship, p_requirement)
        ON CONFLICT (project_id, relationship_id) DO UPDATE SET own_access_tuple_id = EXCLUDED.own_access_tuple_id;
    END IF;
    PERFORM lodge_private.queue_bundle_access(p_project, NULL, NULL, ARRAY(
        SELECT p_relationship UNION
        SELECT i.asset_id FROM lodge_private.asset_access_instances i
        WHERE i.project_id = p_project AND i.asset_kind = 'relationship' AND i.logical_asset_id = p_relationship
    ));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.set_bundled_relationship_requirement(uuid, uuid, uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.lodge_recompute_access_requirement(p_project uuid, p_kind text, p_target uuid)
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
    IF p_kind = 'relationship' THEN
        PERFORM lodge_private.set_bundled_relationship_requirement(p_project, logical_id, requirement);
    END IF;
    RETURN requirement;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_recompute_access_requirement(uuid, text, uuid) FROM PUBLIC;

-- Graph projection edges derive from physical or bundled relationships.
CREATE OR REPLACE FUNCTION public.lodge_projection_edge_access_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    privileged boolean;
    projection_tuple uuid;
    owning_project uuid;
    parent_tenant uuid;
    relationship_tuple uuid;
    relationship_project uuid;
    relationship_tenant uuid;
    matched integer;
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE') INTO privileged
    FROM pg_roles r JOIN pg_class c ON c.oid = TG_RELID WHERE r.rolname = current_user;
    IF NOT privileged THEN
        IF (TG_OP = 'INSERT' AND (
            NEW.own_access_tuple_id IS NOT NULL OR NEW.access_tuple_id IS NOT NULL
        )) OR (TG_OP = 'UPDATE' AND (
            NEW.own_access_tuple_id IS DISTINCT FROM OLD.own_access_tuple_id
            OR NEW.access_tuple_id IS DISTINCT FROM OLD.access_tuple_id
        )) THEN
            RAISE EXCEPTION 'record access can only be changed by governance' USING ERRCODE = '42501';
        END IF;
    END IF;
    SELECT access_tuple_id, project_id, tenant_id INTO projection_tuple, owning_project, parent_tenant
    FROM public.network_graph_projections WHERE id = NEW.projection_id;
    GET DIAGNOSTICS matched = ROW_COUNT;
    IF matched <> 1 THEN
        RAISE EXCEPTION 'invalid or unavailable access parent' USING ERRCODE = '23514';
    END IF;
    IF NEW.tenant_id IS NULL THEN
        NEW.tenant_id := parent_tenant;
    ELSIF NEW.tenant_id IS DISTINCT FROM parent_tenant AND parent_tenant IS NOT NULL THEN
        RAISE EXCEPTION 'access parent belongs to another tenant' USING ERRCODE = '23514';
    END IF;
    IF NEW.relationship_id IS NOT NULL THEN
        SELECT access_tuple_id, project_id, tenant_id
        INTO relationship_tuple, relationship_project, relationship_tenant
        FROM public.entity_relationships WHERE id = NEW.relationship_id;
        GET DIAGNOSTICS matched = ROW_COUNT;
        IF matched = 0 THEN
            relationship_tuple := public.lodge_bundled_relationship_requirement(owning_project, NEW.relationship_id);
            -- Like the physical parent lookup, which runs under the caller's
            -- row-level security, an unprivileged writer must see the parent.
            IF NOT privileged AND relationship_tuple IS NOT NULL AND NOT (
                (SELECT public.lodge_has_access_principal())
                AND relationship_tuple = ANY (ARRAY(SELECT tuple_id FROM public.principal_visible_tuples))
            ) THEN
                RAISE EXCEPTION 'invalid or unavailable access parent' USING ERRCODE = '23514';
            END IF;
            relationship_project := owning_project;
            relationship_tenant := parent_tenant;
        END IF;
        IF relationship_project IS DISTINCT FROM owning_project THEN
            RAISE EXCEPTION 'access parent belongs to another project' USING ERRCODE = '23514';
        END IF;
        IF NEW.tenant_id IS DISTINCT FROM relationship_tenant AND relationship_tenant IS NOT NULL THEN
            RAISE EXCEPTION 'access parent belongs to another tenant' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NEW.own_access_tuple_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE t.id = NEW.own_access_tuple_id AND t.project_id = owning_project
    ) AND privileged THEN
        RAISE EXCEPTION 'record access tuple belongs to another project' USING ERRCODE = '23514';
    END IF;
    NEW.access_tuple_id := public.lodge_combine_access_tuples(
        owning_project, ARRAY[NEW.own_access_tuple_id, projection_tuple, relationship_tuple]);
    RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_projection_edge_access_guard() FROM PUBLIC;

-- A bundled observation changing is a relationship changing: hold and
-- reclassify it, and re-evaluate the rules and people that read it, exactly
-- as the entity_relationships record triggers do.
CREATE OR REPLACE FUNCTION lodge_private.on_bundle_relationship_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    observations text := 'SELECT b.project_id, b.tenant_id, b.branch_scope_id, b.source_entity_id, '
        'o.id, o.target_id, o.ordinal, o.valid_from, o.valid_to FROM %s b CROSS JOIN LATERAL '
        'unnest(b.relationship_ids, b.target_entity_ids, b.mapping_ordinals, b.valid_from_values, '
        'b.valid_to_values) o(id, target_id, ordinal, valid_from, valid_to)';
    changed_rows text := '(SELECT n.* FROM lodge_new_bundle_rows n LEFT JOIN lodge_old_bundle_rows o '
        'USING (branch_scope_id, mapping_id, row_key, chunk_ordinal) WHERE (o.project_id, o.source_entity_id, '
        'o.relationship_ids, o.target_entity_ids, o.mapping_ordinals, o.valid_from_values, o.valid_to_values) '
        'IS DISTINCT FROM (n.project_id, n.source_entity_id, n.relationship_ids, n.target_entity_ids, '
        'n.mapping_ordinals, n.valid_from_values, n.valid_to_values))';
    removed_rows text := '(SELECT o.* FROM lodge_old_bundle_rows o LEFT JOIN lodge_new_bundle_rows n '
        'USING (branch_scope_id, mapping_id, row_key, chunk_ordinal) WHERE (o.project_id, o.source_entity_id, '
        'o.relationship_ids, o.target_entity_ids, o.mapping_ordinals, o.valid_from_values, o.valid_to_values) '
        'IS DISTINCT FROM (n.project_id, n.source_entity_id, n.relationship_ids, n.target_entity_ids, '
        'n.mapping_ordinals, n.valid_from_values, n.valid_to_values))';
    added_sql text;
    removed_sql text;
    projects uuid[];
    project uuid;
BEGIN
    IF TG_OP = 'INSERT' THEN
        added_sql := format(observations, 'lodge_new_bundle_rows');
        removed_sql := format(observations, '(SELECT * FROM lodge_new_bundle_rows WHERE false)');
        SELECT array_agg(DISTINCT project_id) INTO projects FROM lodge_new_bundle_rows;
    ELSIF TG_OP = 'DELETE' THEN
        added_sql := format(observations, '(SELECT * FROM lodge_old_bundle_rows WHERE false)');
        removed_sql := format(observations, 'lodge_old_bundle_rows');
        SELECT array_agg(DISTINCT project_id) INTO projects FROM lodge_old_bundle_rows;
    ELSE
        SELECT array_agg(DISTINCT project_id) INTO projects FROM lodge_new_bundle_rows;
        added_sql := format(observations, changed_rows);
        removed_sql := format(observations, removed_rows);
    END IF;
    IF projects IS NULL OR NOT EXISTS (
        SELECT 1 FROM public.access_rules r WHERE r.project_id = ANY(projects) AND r.enabled
          AND 'relationship' = ANY(r.watch_kinds)
    ) THEN
        RETURN NULL;
    END IF;
    EXECUTE format(
        'CREATE TEMP TABLE IF NOT EXISTS lodge_bundle_observation_changes ('
        'added boolean, project_id uuid, tenant_id uuid, source_id uuid, id uuid, target_id uuid'
        ') ON COMMIT DROP');
    TRUNCATE lodge_bundle_observation_changes;
    EXECUTE format(
        'INSERT INTO lodge_bundle_observation_changes '
        'SELECT true, a.project_id, a.tenant_id, a.source_entity_id, a.id, a.target_id FROM ((%1$s) EXCEPT (%2$s)) a '
        'UNION SELECT false, r.project_id, r.tenant_id, r.source_entity_id, r.id, r.target_id FROM ((%2$s) EXCEPT (%1$s)) r',
        added_sql, removed_sql);
    FOREACH project IN ARRAY projects LOOP
        IF NOT lodge_private.rules_watch(project, 'relationship')
           OR NOT EXISTS (SELECT 1 FROM lodge_bundle_observation_changes c WHERE c.project_id = project) THEN
            CONTINUE;
        END IF;
        PERFORM lodge_private.invalidate_rule_dependents(project, 'relationship');
        IF lodge_private.rules_select(project, 'relationship') THEN
            PERFORM lodge_private.hold_access_record(project, 'relationship', c.id)
            FROM (SELECT DISTINCT id FROM lodge_bundle_observation_changes
                  WHERE project_id = project AND added ORDER BY id) c;
        END IF;
        INSERT INTO public.access_work(tenant_id, project_id, kind, asset_kind, target_id)
        SELECT DISTINCT ON (w.kind, w.id) w.tenant_id, project, 'record', w.kind, w.id::text FROM (
            SELECT c.tenant_id, 'relationship' AS kind, c.id FROM lodge_bundle_observation_changes c
            WHERE c.project_id = project
            UNION ALL SELECT c.tenant_id, 'entity', c.source_id FROM lodge_bundle_observation_changes c
            WHERE c.project_id = project AND NOT c.added
            UNION ALL SELECT c.tenant_id, 'entity', c.target_id FROM lodge_bundle_observation_changes c
            WHERE c.project_id = project AND NOT c.added
        ) w
        ON CONFLICT (project_id, asset_kind, target_id) WHERE kind = 'record' AND status = 'queued'
        DO UPDATE SET payload = access_work.payload - 'expand';
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.on_bundle_relationship_change() FROM PUBLIC;

-- Facts that drive access are protected whether stored as rows or bundle slots.
-- Bundled observations as the relationship rows the grant-input guard checks:
-- the representative observation per namespace and id, in the record shape the
-- governance worker classifies (bundled_relationships._OBSERVATION_JSON).
CREATE OR REPLACE FUNCTION lodge_private.bundled_input_rows_sql(p_rows text) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT format($rows$
        SELECT DISTINCT ON (b.branch_scope_id, o.id) b.branch_scope_id AS scope, o.id,
            jsonb_build_object('id', o.id, 'project_id', b.project_id, 'tenant_id', b.tenant_id,
                'project_branch_id', b.project_branch_id, 'from_entity_id', b.source_entity_id,
                'to_entity_id', o.target_id,
                'relationship_type', m.mapping_config->'relationship_mappings'->o.ordinal->>'relationship_type',
                'properties', '{}'::jsonb, 'valid_from', o.valid_from, 'valid_to', o.valid_to,
                'source_mapping_id', b.mapping_id,
                'source_materialization_id', r.source_materialization_id) AS row
        FROM %1$s b
        CROSS JOIN LATERAL unnest(b.relationship_ids, b.target_entity_ids, b.mapping_ordinals,
            b.valid_from_values, b.valid_to_values) WITH ORDINALITY o(id, target_id, ordinal, valid_from, valid_to, slot)
        LEFT JOIN public.tabular_ontology_mappings m ON m.id = b.mapping_id
        LEFT JOIN public.ontology_projection_runs r ON r.id = b.relationship_projection_run_id
        ORDER BY b.branch_scope_id, o.id, b.bundle_id, o.slot
    $rows$, p_rows)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.bundled_input_rows_sql(text) FROM PUBLIC;

-- guard_grant_input_statement (0704b) reads bundled observations through
-- bundled_input_rows_sql.

