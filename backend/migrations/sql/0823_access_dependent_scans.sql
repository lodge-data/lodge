-- A change to a record that a related classification rule reads names the
-- records it came from. The governance worker finds what depends on them,
-- holds those records and queues their reclassification. Until it has, the
-- rule counts as applying, so nothing reads a stale requirement.
CREATE TABLE lodge_private.access_dependent_scans (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL REFERENCES public.access_rules(id) ON DELETE CASCADE,
    seeds jsonb NOT NULL CHECK (jsonb_typeof(seeds) = 'array' AND jsonb_array_length(seeds) > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_access_dependent_scans_rule ON lodge_private.access_dependent_scans(rule_id);
CREATE INDEX ix_access_dependent_scans_project ON lodge_private.access_dependent_scans(project_id);

-- The records a written row stands for: the row itself and, for a
-- relationship, both entities it joins. NULL when no row is known.
CREATE FUNCTION lodge_private.dependent_seeds(p_kind text, p_rows jsonb[])
RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT jsonb_agg(DISTINCT seed) FROM unnest(p_rows) AS written(row_data)
    CROSS JOIN LATERAL (
        SELECT jsonb_build_object('kind', p_kind, 'id', written.row_data->>'id')
        WHERE written.row_data->>'id' IS NOT NULL
        UNION ALL
        SELECT jsonb_build_object('kind', 'entity', 'id', written.row_data->>endpoint.name)
        FROM unnest(ARRAY['from_entity_id', 'to_entity_id']) AS endpoint(name)
        WHERE p_kind = 'relationship' AND written.row_data->>endpoint.name IS NOT NULL
    ) AS found(seed)
$fn$;

-- Apply these classification rules to every record again. Until each has,
-- the refresh barrier treats it as applying.
CREATE FUNCTION lodge_private.reapply_classification_rules(p_rules uuid[])
RETURNS void LANGUAGE sql SET search_path = pg_catalog, public, pg_temp AS $fn$
    WITH reset AS (
        UPDATE public.access_rules SET applied_version = 0
        WHERE id = ANY(p_rules) AND enabled AND kind = 'classification'
        RETURNING id, tenant_id, project_id
    )
    INSERT INTO public.access_work(tenant_id, project_id, kind, rule_id, payload)
    SELECT reset.tenant_id, reset.project_id, 'rule_apply', reset.id,
           '{"rule_kind":"classification"}'::jsonb FROM reset
    WHERE NOT EXISTS (SELECT 1 FROM public.access_work w WHERE w.rule_id = reset.id
                      AND w.kind = 'rule_apply' AND w.status IN ('queued', 'running'));
$fn$;

-- A content write withdraws, in the writer's transaction, only the grants of
-- rules that read what it changed (rule_reads_change). Role, group, claim,
-- capability and direct grants read no records and stay in force. A rewrite
-- that leaves every rule's projection unchanged withdraws and queues nothing,
-- so readers keep their access while a pipeline rewrites records.
--
-- A related classification rule that reads the change gets a dependent scan
-- of `p_seeds`. Only without seeds, when the caller cannot say which records
-- changed, is the whole rule reapplied.
CREATE FUNCTION lodge_private.invalidate_rule_dependents(
    p_project uuid, p_kind text, p_old jsonb, p_new jsonb, p_seeds jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    stale uuid[];
    refresh boolean;
    related uuid[];
BEGIN
    SELECT array_agg(r.id) FILTER (
               WHERE lodge_private.rule_reads_change(r.definition, p_kind, p_old, p_new, true)),
           bool_or(lodge_private.rule_reads_change(r.definition, p_kind, p_old, p_new, false))
      INTO stale, refresh
      FROM public.access_rules r
     WHERE r.project_id = p_project AND r.enabled AND r.kind = 'grant'
       AND p_kind = ANY(r.watch_kinds);
    IF stale IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
        DELETE FROM public.access_principal_grants g
        WHERE g.project_id = p_project AND g.source_id = ANY(stale);
    END IF;
    IF coalesce(refresh, false) THEN
        PERFORM lodge_private.enqueue_principal_work(NULL, p_project, NULL, NULL);
    END IF;
    SELECT array_agg(r.id) INTO related FROM public.access_rules r
    WHERE r.project_id = p_project AND r.enabled AND r.kind = 'classification'
      AND p_kind = ANY(r.watch_kinds)
      AND jsonb_path_exists(r.definition, '$.** ? (@.source == "related")')
      AND lodge_private.rule_reads_change(r.definition, p_kind, p_old, p_new, false);
    IF related IS NULL THEN
        RETURN;
    END IF;
    IF p_seeds IS NOT NULL AND jsonb_array_length(p_seeds) > 0 THEN
        INSERT INTO lodge_private.access_dependent_scans(project_id, rule_id, seeds)
        SELECT p_project, rule_id, p_seeds FROM unnest(related) AS rule_id;
    ELSE
        PERFORM lodge_private.reapply_classification_rules(related);
    END IF;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.invalidate_rule_dependents(
    p_project uuid, p_kind text, p_old jsonb, p_new jsonb
) RETURNS void LANGUAGE sql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT lodge_private.invalidate_rule_dependents(
        p_project, p_kind, p_old, p_new, lodge_private.dependent_seeds(p_kind, ARRAY[p_old, p_new]))
$fn$;

-- Callers that know which records changed, but not the rows themselves.
CREATE FUNCTION lodge_private.invalidate_rule_dependents(p_project uuid, p_kind text, p_seeds jsonb)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT lodge_private.invalidate_rule_dependents(p_project, p_kind, NULL, NULL, p_seeds)
$fn$;

REVOKE ALL ON FUNCTION lodge_private.dependent_seeds(text, jsonb[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.reapply_classification_rules(uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.invalidate_rule_dependents(uuid, text, jsonb, jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.invalidate_rule_dependents(uuid, text, jsonb) FROM PUBLIC;
