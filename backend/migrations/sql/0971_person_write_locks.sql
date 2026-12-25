-- A person's save names what it depends on: the access rules as committed, and
-- the access requirement of each record it writes or links to. Both are shared,
-- so saves never exclude each other. A source refresh and an access
-- recalculation hold neither for a whole project.
--
-- 1966 is the access policy of a project. ``commit_access_rule_change`` takes it
-- exclusively while a rule change commits.
-- 1964 is one record's requirement. ``lodge_recompute_access_requirement`` takes
-- it exclusively before changing that record's requirement, so a child written
-- here cannot inherit a requirement that is being replaced.
CREATE OR REPLACE FUNCTION public.lodge_share_access_inputs(
    p_project uuid, p_kind text, p_ids uuid[], p_entities uuid[]
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE record_key text;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(hashtextextended(p_project::text, 1966));
    -- One order for every caller, so two saves never wait on each other in turn.
    FOR record_key IN
        WITH touched(kind, id) AS (
            SELECT p_kind, unnest(p_ids)
            UNION SELECT 'entity', unnest(p_entities)
            UNION SELECT 'entity', endpoint.id
            FROM public.entity_relationships r
            CROSS JOIN LATERAL (VALUES (r.from_entity_id), (r.to_entity_id)) endpoint(id)
            WHERE p_kind = 'relationship' AND r.project_id = p_project AND r.id = ANY(p_ids)
        )
        SELECT DISTINCT t.kind || ':' || coalesce(i.logical_asset_id, t.id)::text
        FROM touched t LEFT JOIN lodge_private.asset_access_instances i
          ON i.project_id = p_project AND i.asset_kind = t.kind AND i.asset_id = t.id
        WHERE t.id IS NOT NULL
        ORDER BY 1
    LOOP
        PERFORM pg_advisory_xact_lock_shared(hashtextextended(record_key, 1964));
    END LOOP;
END
$fn$;

REVOKE ALL ON FUNCTION public.lodge_share_access_inputs(uuid, text, uuid[], uuid[]) FROM PUBLIC;
DO $grant$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_share_access_inputs(uuid, text, uuid[], uuid[])
            TO lodge_app;
    END IF;
END $grant$;

-- Whether this transaction already shares the project's access policy.
CREATE OR REPLACE FUNCTION lodge_private.shares_access_inputs(p_project uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM pg_locks held
        WHERE held.pid = pg_backend_pid() AND held.locktype = 'advisory' AND held.objsubid = 1
          AND held.granted AND ((held.classid::bigint << 32) | held.objid::bigint)
              = hashtextextended(p_project::text, 1966)
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_private.shares_access_inputs(uuid) FROM PUBLIC;

-- Runs when the rule change commits. It waits for saves that checked the old
-- rules, whose records the rule's application then finds, and lets the next save
-- start once the new rule is visible. Deferring it keeps the exclusive hold to
-- the commit itself, however long the transaction that changed the rule ran.
CREATE OR REPLACE FUNCTION lodge_private.commit_access_rule_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE changed public.access_rules%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN changed := OLD; ELSE changed := NEW; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(changed.project_id::text, 1966));
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.commit_access_rule_change() FROM PUBLIC;

-- Each transaction queues its own refresh. A shared queued row made a save wait
-- for whoever inserted it first, a source refresh included, and let a worker
-- take that row and finish before the save it was meant to cover had committed.
-- The worker drops the duplicates when it leases one (``principal_work``).
CREATE OR REPLACE FUNCTION lodge_private.enqueue_principal_work(
    p_tenant uuid, p_project uuid, p_kind text, p_id text
) RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    INSERT INTO public.access_work(tenant_id, project_id, kind, principal_kind, target_id, payload)
    SELECT p.tenant_id, p.id, 'principal', p_kind, p_id,
        jsonb_build_object('writer_xact', pg_current_xact_id()::text)
    FROM public.projects p
    WHERE (p_project IS NULL OR p.id = p_project)
      AND p.tenant_id IS NOT DISTINCT FROM coalesce(p_tenant, p.tenant_id)
      AND EXISTS (SELECT 1 FROM public.access_rules r
                  WHERE r.project_id = p.id AND r.enabled AND r.kind = 'grant')
    ON CONFLICT DO NOTHING
$fn$;

-- Readers follow a stream by sequence, so within one stream sequences must become
-- visible in order. Allocating the final one here, under the stream's lock, gives
-- that order while holding the lock only for the commit. The row was invisible to
-- everyone else until now, so nothing has read the sequence it was inserted with.
CREATE OR REPLACE FUNCTION lodge_private.commit_operational_map_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(
        NEW.project_id::text || ':' || coalesce(NEW.project_branch_id::text, 'main'), 0));
    UPDATE public.operational_map_events
    SET sequence = nextval('public.operational_map_events_sequence_seq')
    WHERE sequence = NEW.sequence;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.commit_operational_map_event() FROM PUBLIC;
