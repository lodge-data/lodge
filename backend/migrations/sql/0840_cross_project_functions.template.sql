-- Definer functions of cross-project links (revision 0840).
--
-- What depends on a project's records must not shrink to what the caller may read,
-- or a person could remove an entity, type or project that a project they cannot
-- read still links to. Each function answers only for a project of the caller's
-- own organization that the caller reads, and names a dependent project only when
-- the caller reads it too (an unreadable one is reported without its id).
--
-- The privileged-invoker test (filled in by backend/migrations/cross_project_links.py)
-- is true for a system worker on the owner connection without a principal. The
-- readable-projects array is the caller's readable projects, as the project-read
-- policy computes them, restricted to the caller's own principal rows because a
-- definer bypasses the policy on principal_readable_projects.

-- Projects that link into p_owner, with how many links, relationship type sides and
-- active tabular mappings each holds that name p_owner.
CREATE OR REPLACE FUNCTION public.lodge_inbound_link_projects(p_owner uuid)
RETURNS TABLE (linking_project_id uuid, links bigint, relationship_types bigint, mappings bigint)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT CASE WHEN __PRIVILEGED__ OR dependent.project_id = ANY (__READABLE__)
                THEN dependent.project_id END,
           sum(dependent.links)::bigint, sum(dependent.types)::bigint,
           sum(dependent.mappings)::bigint
    FROM (
        SELECT r.project_id, count(*) AS links, 0 AS types, 0 AS mappings
        FROM public.entity_relationships r
        WHERE r.to_entity_project_id = p_owner GROUP BY r.project_id
        UNION ALL
        SELECT r.project_id, count(*), 0, 0 FROM public.entity_relationships r
        WHERE r.from_entity_project_id = p_owner GROUP BY r.project_id
        UNION ALL
        SELECT t.project_id, 0, count(*), 0 FROM public.relationship_type_definitions t
        WHERE t.from_type_project_id = p_owner OR t.to_type_project_id = p_owner
        GROUP BY t.project_id
        UNION ALL
        SELECT m.project_id, 0, 0, count(DISTINCT m.id)
        FROM public.tabular_ontology_mappings m
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE WHEN jsonb_typeof(m.mapping_config::jsonb -> 'relationship_mappings') = 'array'
                 THEN m.mapping_config::jsonb -> 'relationship_mappings' ELSE '[]'::jsonb END
        ) AS rel
        WHERE m.status = 'active' AND m.project_id <> p_owner
          AND rel ->> 'target_project_id' = p_owner::text
        GROUP BY m.project_id
    ) dependent
    WHERE public.lodge_access_scope(p_owner) IS NOT NULL
      AND (__PRIVILEGED__ OR p_owner = ANY (__READABLE__))
    GROUP BY 1
$fn$;

-- For each of p_entities that the caller can see, the projects that link to it.
CREATE OR REPLACE FUNCTION public.lodge_inbound_link_entities(p_entities uuid[])
RETURNS TABLE (entity_id uuid, linking_project_id uuid, links bigint)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT linked.entity_id,
           CASE WHEN __PRIVILEGED__ OR linked.project_id = ANY (__READABLE__)
                THEN linked.project_id END,
           sum(linked.links)::bigint
    FROM (
        SELECT r.to_entity_id AS entity_id, r.project_id, count(*) AS links
        FROM unnest(p_entities) wanted(entity_id)
        JOIN public.entity_relationships r ON r.to_entity_id = wanted.entity_id
        WHERE r.to_entity_project_id IS NOT NULL
        GROUP BY r.to_entity_id, r.project_id
        UNION ALL
        SELECT r.from_entity_id, r.project_id, count(*)
        FROM unnest(p_entities) wanted(entity_id)
        JOIN public.entity_relationships r ON r.from_entity_id = wanted.entity_id
        WHERE r.from_entity_project_id IS NOT NULL
        GROUP BY r.from_entity_id, r.project_id
    ) linked
    JOIN public.entities owner_entity ON owner_entity.id = linked.entity_id
    WHERE public.lodge_access_tenant_visible(owner_entity.tenant_id)
      AND (__PRIVILEGED__ OR (
          owner_entity.project_id = ANY (__READABLE__)
          AND (owner_entity.access_tuple_id IS NULL OR EXISTS (
              SELECT 1 FROM public.principal_visible_tuples visible
              WHERE visible.tuple_id = owner_entity.access_tuple_id
                AND visible.principal_kind = current_setting('lodge.principal_kind', true)
                AND visible.principal_id = current_setting('lodge.principal_id', true)))))
    GROUP BY 1, 2
$fn$;

-- Relationship types and active mappings of other projects that use p_owner's entity type.
CREATE OR REPLACE FUNCTION public.lodge_entity_type_dependents(p_owner uuid, p_type text)
RETURNS TABLE (kind text, dependent_project_id uuid, dependent_id uuid, dependent_name text)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT CASE WHEN dependent.readable THEN dependent.kind ELSE 'restricted' END,
           CASE WHEN dependent.readable THEN dependent.project_id END,
           CASE WHEN dependent.readable THEN dependent.id END,
           CASE WHEN dependent.readable THEN dependent.name END
    FROM (
        SELECT 'relationship_type' AS kind, t.project_id, t.id, t.name::text AS name,
               __PRIVILEGED__ OR t.project_id = ANY (__READABLE__) AS readable
        FROM public.relationship_type_definitions t
        WHERE (t.from_type_project_id = p_owner AND t.from_entity_type = p_type)
           OR (t.to_type_project_id = p_owner AND t.to_entity_type = p_type)
        UNION ALL
        SELECT 'tabular_mapping', m.project_id, m.id, m.name::text,
               __PRIVILEGED__ OR m.project_id = ANY (__READABLE__)
        FROM public.tabular_ontology_mappings m
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE WHEN jsonb_typeof(m.mapping_config::jsonb -> 'relationship_mappings') = 'array'
                 THEN m.mapping_config::jsonb -> 'relationship_mappings' ELSE '[]'::jsonb END
        ) AS rel
        WHERE m.status = 'active' AND m.project_id <> p_owner
          AND rel ->> 'target_project_id' = p_owner::text
          AND (rel ->> 'target_entity_type' = p_type
               OR EXISTS (SELECT 1 FROM public.tabular_ontology_mappings target
                          WHERE target.id::text = rel ->> 'target_mapping_id'
                            AND target.mapping_config ->> 'entity_type' = p_type))
    ) dependent
    WHERE public.lodge_access_scope(p_owner) IS NOT NULL
      AND (__PRIVILEGED__ OR p_owner = ANY (__READABLE__))
$fn$;

-- Whether reads of p_project can return another project's records: an edge of it
-- reaches another project, a relationship type of it names another project, or a
-- projection of it holds another project's nodes. The same shape as
-- lodge_project_has_access_tuples: a tenant check, then index probes only. Every
-- probe is answered from a partial index whose entries exist only for
-- cross-project rows.
CREATE OR REPLACE FUNCTION public.lodge_project_has_cross_project_links(p_project uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    project_tenant uuid;
BEGIN
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND OR (tenant IS NOT NULL AND project_tenant IS NOT NULL
                     AND project_tenant IS DISTINCT FROM tenant) THEN
        RETURN false;
    END IF;
    -- A caller who cannot read the project learns nothing: it reads none of its records,
    -- so no cached read of the project depends on it. The readable test runs only for a
    -- project that has links, so the common answer costs the index probes alone.
    RETURN (EXISTS (
            SELECT 1 FROM public.entity_relationships r
            WHERE r.project_id = p_project
              AND (r.from_entity_project_id IS NOT NULL OR r.to_entity_project_id IS NOT NULL))
        OR EXISTS (
            SELECT 1 FROM public.relationship_type_definitions t
            WHERE t.project_id = p_project
              AND (t.from_type_project_id IS NOT NULL OR t.to_type_project_id IS NOT NULL))
        OR EXISTS (
            SELECT 1 FROM public.network_graph_projections g
            JOIN public.network_graph_projection_nodes n ON n.projection_id = g.id
            WHERE g.project_id = p_project AND n.entity_project_id IS NOT NULL))
        AND (__PRIVILEGED__ OR (p_project = ANY (__READABLE__)) IS TRUE);
END
$fn$;

-- Which of p_entities, all entities of p_project, other projects link to. A system
-- archive (a materialization cleanup, a removed source document) calls it once per
-- batch so the archived records it names keep a tombstone. A project that no other
-- project links into answers from two partial-index probes and never looks at the
-- batch.
CREATE OR REPLACE FUNCTION public.lodge_inbound_linked_entities(p_project uuid, p_entities uuid[])
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF public.lodge_access_scope(p_project) IS NULL
       OR NOT (__PRIVILEGED__ OR p_project = ANY (__READABLE__)) THEN
        RETURN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.entity_relationships r
                   WHERE r.to_entity_project_id = p_project)
       AND NOT EXISTS (SELECT 1 FROM public.entity_relationships r
                       WHERE r.from_entity_project_id = p_project) THEN
        RETURN;
    END IF;
    RETURN QUERY
        SELECT wanted.entity_id
        FROM unnest(p_entities) AS wanted(entity_id)
        WHERE EXISTS (SELECT 1 FROM public.entity_relationships r
                      WHERE r.to_entity_id = wanted.entity_id
                        AND r.to_entity_project_id = p_project)
           OR EXISTS (SELECT 1 FROM public.entity_relationships r
                      WHERE r.from_entity_id = wanted.entity_id
                        AND r.from_entity_project_id = p_project);
END
$fn$;

-- The projects that have ever written an edge into another project. The edge stamp
-- trigger records them. A project stays listed after its last such edge is gone,
-- which only costs it the per-row checks below. Child-record policies compare a
-- row's project against this list, so a project without cross-project edges never
-- runs their parent probe. The child-record trigger (0840_write_stamps.sql) lists the
-- project of a child row that names another project's entity. The list is not
-- filtered by tenant: a child row is visible to readers of its project, which may
-- reach it through a viewer, publication or tenant-receipt path, and dropping a
-- listed project for any reader would pass its rows by the first arm.
CREATE OR REPLACE FUNCTION public.lodge_cross_project_link_projects()
RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER ROWS 10
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT linking.project_id FROM lodge_private.cross_project_link_projects linking
$fn$;

-- Rule 7 on a stamped row: each endpoint of another project is in a project the caller
-- reads, and its entity is visible to the caller. Read policies call these only for a
-- row that carries a stamp (or a manual relationship run), and the planner never
-- inlines plpgsql, so a same-project read never plans the probes.
--
-- lodge_entity_read_inputs gathers, under the caller's row security, what the entity
-- read policies compare an entity against: the readable projects (lodge_project_read),
-- the visible access tuples and whether a principal is set (lodge_record_access), the
-- held entity ids (lodge_access_record_hold) and the projects with a pending access
-- refresh (lodge_access_refresh_barrier). A policy reads it as one InitPlan, built once
-- per statement and only when a stamped row asks for it.
--
-- lodge_link_endpoints_known decides from columns: the definer reads each named
-- entity's project, tenant and access tuple by primary key and applies exactly those
-- tests, so a stamped row costs one key lookup instead of the entity policies'
-- InitPlans. It returns NULL when an entity has no tenant, whose test needs the project
-- row, and the caller then runs lodge_link_endpoints_visible, the same check through
-- row security. p_require refuses a missing entity id (a manual run names both). The
-- tests mirror the SELECT policies on entities, and a contract test pins those policies
-- so a change to them fails until this function follows.
--
-- The inputs come from the caller, so a caller with raw SQL can ask whether an entity
-- id it already holds matches inputs of its choosing. That does not widen the trust
-- boundary: the same caller can set lodge.principal_kind and lodge.principal_id and
-- read as any principal. EXECUTE is still granted to the runtime role only.
DO $type$ BEGIN
    IF to_regtype('public.lodge_entity_read_inputs') IS NULL THEN
        CREATE TYPE public.lodge_entity_read_inputs AS (
            tenant uuid, principal boolean, readable uuid[], tuples uuid[], held uuid[],
            pending uuid[]);
    END IF;
END $type$;

CREATE OR REPLACE FUNCTION public.lodge_entity_read_inputs()
RETURNS public.lodge_entity_read_inputs LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    RETURN ROW(
        NULLIF(current_setting('lodge.tenant_id', true), '')::uuid,
        public.lodge_has_access_principal(),
        __CALLER_READABLE__,
        ARRAY(SELECT visible.tuple_id FROM public.principal_visible_tuples visible),
        ARRAY(SELECT public.lodge_access_held_ids('entity')),
        ARRAY(SELECT public.lodge_pending_access_projects()))::public.lodge_entity_read_inputs;
END
$fn$;

-- Each side is a stamp (the project of a foreign endpoint, or NULL) and an entity to
-- show (or NULL). A stamp without an entity only needs its project readable.
CREATE OR REPLACE FUNCTION public.lodge_link_endpoints_known(
    p_from_project uuid, p_from_entity uuid, p_to_project uuid, p_to_entity uuid,
    p_require boolean, p_inputs public.lodge_entity_read_inputs)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    side integer;
    stamp uuid;
    endpoint uuid;
    found_project uuid;
    found_tenant uuid;
    found_tuple uuid;
    undecided boolean := false;
BEGIN
    IF p_inputs.principal IS NOT TRUE THEN
        RETURN false;
    END IF;
    FOR side IN 1..2 LOOP
        IF side = 1 THEN
            stamp := p_from_project;
            endpoint := p_from_entity;
        ELSE
            stamp := p_to_project;
            endpoint := p_to_entity;
        END IF;
        IF endpoint IS NULL THEN
            IF p_require OR (stamp IS NOT NULL AND (stamp = ANY (p_inputs.readable)) IS NOT TRUE) THEN
                RETURN false;
            END IF;
            CONTINUE;
        END IF;
        SELECT e.project_id, e.tenant_id, e.access_tuple_id
          INTO found_project, found_tenant, found_tuple
          FROM public.entities e WHERE e.id = endpoint;
        IF NOT FOUND
           OR (found_project = ANY (p_inputs.readable)) IS NOT TRUE
           OR (stamp IS NOT NULL AND stamp IS DISTINCT FROM found_project
               AND (stamp = ANY (p_inputs.readable)) IS NOT TRUE)
           OR (found_tuple IS NOT NULL AND (found_tuple = ANY (p_inputs.tuples)) IS NOT TRUE)
           OR (endpoint <> ALL (p_inputs.held)) IS NOT TRUE
           OR (found_project <> ALL (p_inputs.pending)) IS NOT TRUE THEN
            RETURN false;
        END IF;
        IF p_inputs.tenant IS NOT NULL AND found_tenant IS DISTINCT FROM p_inputs.tenant THEN
            IF found_tenant IS NOT NULL THEN
                RETURN false;
            END IF;
            undecided := true;
        END IF;
    END LOOP;
    RETURN CASE WHEN undecided THEN NULL ELSE true END;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_link_endpoints_visible(
    p_from_project uuid, p_from_entity uuid, p_to_project uuid, p_to_entity uuid,
    p_require boolean)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF (p_from_project IS NOT NULL AND (p_from_project = ANY (__CALLER_READABLE__)) IS NOT TRUE)
       OR (p_to_project IS NOT NULL AND (p_to_project = ANY (__CALLER_READABLE__)) IS NOT TRUE)
       OR (p_require AND (p_from_entity IS NULL OR p_to_entity IS NULL)) THEN
        RETURN false;
    END IF;
    RETURN NOT EXISTS (
        SELECT 1 FROM unnest(ARRAY[p_from_entity, p_to_entity]) AS endpoint(id)
        WHERE endpoint.id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM public.entities visible WHERE visible.id = endpoint.id));
END
$fn$;

-- Child records of a relationship in a linking project (rule 7). The child-record
-- policies decide a row of any other project by their first arm and never call these.
--
-- lodge_relationship_child_known decides a row from columns, like
-- lodge_link_endpoints_known: the row is hidden when its relationship carries an
-- endpoint stamp whose endpoint the caller may not see, or when one of its own
-- endpoints belongs to another project (or is gone) and the caller may not see it. A
-- definer reads the stamps because a hidden edge is exactly the one the caller cannot
-- see; every lookup is by primary key. A bundled relationship is never in
-- entity_relationships and never reaches another project, because a bundle's targets
-- belong to the bundle's own project. NULL (an entity with no tenant) falls back to
-- lodge_relationship_child_visible, which asks through the caller's row security. A
-- project outside the inputs' readable projects is false, so the function never tells
-- a caller which entities a project it cannot read holds.
CREATE OR REPLACE FUNCTION public.lodge_relationship_child_known(
    p_project uuid, p_relationship uuid, p_endpoints uuid[],
    p_inputs public.lodge_entity_read_inputs)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    edge_project uuid;
    from_project uuid;
    from_entity uuid;
    to_project uuid;
    to_entity uuid;
    endpoint uuid;
    endpoint_project uuid;
    verdict boolean := true;
BEGIN
    IF p_project IS NOT NULL AND (p_project = ANY (p_inputs.readable)) IS NOT TRUE THEN
        RETURN false;
    END IF;
    IF p_relationship IS NOT NULL THEN
        SELECT r.project_id, r.from_entity_project_id, r.from_entity_id,
               r.to_entity_project_id, r.to_entity_id
          INTO edge_project, from_project, from_entity, to_project, to_entity
          FROM public.entity_relationships r WHERE r.id = p_relationship;
        IF from_project IS NOT NULL OR to_project IS NOT NULL THEN
            verdict := public.lodge_link_endpoints_known(
                from_project, CASE WHEN from_project IS NOT NULL THEN from_entity END,
                to_project, CASE WHEN to_project IS NOT NULL THEN to_entity END,
                false, p_inputs);
            IF verdict IS NOT TRUE THEN
                RETURN verdict;
            END IF;
        END IF;
    END IF;
    FOREACH endpoint IN ARRAY coalesce(p_endpoints, '{}'::uuid[]) LOOP
        CONTINUE WHEN endpoint IS NULL;
        -- An unstamped end of the row's own relationship is in the relationship's project.
        CONTINUE WHEN edge_project = p_project
            AND ((endpoint = from_entity AND from_project IS NULL)
                 OR (endpoint = to_entity AND to_project IS NULL));
        SELECT e.project_id INTO endpoint_project FROM public.entities e WHERE e.id = endpoint;
        IF NOT FOUND THEN
            RETURN false;
        END IF;
        CONTINUE WHEN endpoint_project = p_project;
        verdict := public.lodge_link_endpoints_known(
            endpoint_project, endpoint, NULL, NULL, false, p_inputs);
        IF verdict IS NOT TRUE THEN
            RETURN verdict;
        END IF;
    END LOOP;
    RETURN true;
END
$fn$;

-- The fallback: the same decision through the caller's row security.
-- lodge_relationship_child_reach names the entities the row reaches in other projects
-- (the stamped ends of its relationship, and its own endpoints outside p_project or
-- gone), read by the definer for the reason above. Each must be visible to the caller.
-- It answers only for a project the caller reads and only that project's own
-- relationship; for any other project it is NULL, which hides the row.
CREATE OR REPLACE FUNCTION public.lodge_relationship_child_reach(
    p_project uuid, p_relationship uuid, p_endpoints uuid[])
RETURNS uuid[] LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT CASE WHEN __PRIVILEGED__ OR p_project = ANY (__READABLE__) THEN ARRAY(
        SELECT side.id
          FROM public.entity_relationships r
         CROSS JOIN LATERAL (VALUES (r.from_entity_project_id, r.from_entity_id),
                                    (r.to_entity_project_id, r.to_entity_id)) AS side(stamp, id)
         WHERE r.id = p_relationship AND r.project_id = p_project AND side.stamp IS NOT NULL
        UNION
        SELECT endpoint.id FROM unnest(p_endpoints) AS endpoint(id)
         WHERE endpoint.id IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM public.entities e
                           WHERE e.id = endpoint.id AND e.project_id = p_project)) END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_relationship_child_visible(
    p_project uuid, p_relationship uuid, p_endpoints uuid[])
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    reach uuid[] := public.lodge_relationship_child_reach(p_project, p_relationship, p_endpoints);
BEGIN
    RETURN reach IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM unnest(reach) AS reached(id)
         WHERE NOT EXISTS (SELECT 1 FROM public.entities visible WHERE visible.id = reached.id));
END
$fn$;

-- lodge_network_graph_foreign_digest: what a linking project's graph projection
-- reads from one owner, as an opaque digest. The projection draws the owner's
-- live Main entities at the far end of its links and follows the owner's certified
-- active revision, so only those two inputs are digested: one index count over the
-- owner's entities and a revision lookup, instead of the owner's sixteen graph
-- sources. A project of another tenant, of a tenant the session is not in, or one
-- the caller cannot read digests to NULL.
CREATE OR REPLACE FUNCTION public.lodge_network_graph_foreign_digest(p_project uuid, p_owner uuid)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT md5(concat_ws('|',
        owner.active_entity_graph_revision_id,
        revision.updated_at,
        EXISTS (
            SELECT 1 FROM public.entity_graph_effective_membership_completions done
             WHERE done.revision_id = owner.active_entity_graph_revision_id
        ),
        live.entity_count,
        live.last_updated))
      FROM public.projects home
      JOIN public.projects owner
        ON owner.id = p_owner AND owner.id <> home.id
       AND owner.tenant_id IS NOT DISTINCT FROM home.tenant_id
      LEFT JOIN public.entity_graph_revisions revision
        ON revision.id = owner.active_entity_graph_revision_id
      CROSS JOIN LATERAL (
          SELECT count(*) AS entity_count, max(owned.updated_at) AS last_updated
            FROM public.entities owned
           WHERE owned.project_id = owner.id
             AND owned.tenant_id IS NOT DISTINCT FROM owner.tenant_id
             AND owned.archived_at IS NULL
             AND __MAIN_OWNED_ENTITY__
      ) live
     WHERE home.id = p_project
       AND (nullif(current_setting('lodge.tenant_id', true), '') IS NULL
            OR home.tenant_id = nullif(current_setting('lodge.tenant_id', true), '')::uuid)
       AND (__PRIVILEGED__ OR home.id = ANY (__READABLE__))
$fn$;

DO $grant$
DECLARE
    fn text;
BEGIN
    FOREACH fn IN ARRAY ARRAY[
        'public.lodge_inbound_link_projects(uuid)',
        'public.lodge_inbound_link_entities(uuid[])',
        'public.lodge_inbound_linked_entities(uuid, uuid[])',
        'public.lodge_entity_type_dependents(uuid, text)',
        'public.lodge_project_has_cross_project_links(uuid)',
        'public.lodge_cross_project_link_projects()',
        'public.lodge_relationship_child_reach(uuid, uuid, uuid[])',
        'public.lodge_relationship_child_known(uuid, uuid, uuid[], public.lodge_entity_read_inputs)',
        'public.lodge_link_endpoints_known(uuid, uuid, uuid, uuid, boolean, public.lodge_entity_read_inputs)',
        'public.lodge_network_graph_foreign_digest(uuid, uuid)',
        'public.lodge_entity_read_inputs()',
        'public.lodge_link_endpoints_visible(uuid, uuid, uuid, uuid, boolean)',
        'public.lodge_relationship_child_visible(uuid, uuid, uuid[])'
    ] LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', fn);
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO lodge_app', fn);
        END IF;
    END LOOP;
END
$grant$;
