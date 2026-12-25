-- A data write that a grant rule reads queues a refresh of everyone's grants.
-- It no longer deletes the rule's grants first: each person keeps the keys
-- the rule last gave them until the refresh replaces them with exactly what
-- the rule gives now (grants.refresh_principal). Deleting first hid every
-- record those keys opened, for every person in the project, until the
-- refresh finished.
CREATE OR REPLACE FUNCTION lodge_private.invalidate_rule_dependents(
    p_project uuid, p_kind text, p_old jsonb, p_new jsonb, p_seeds jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public', 'pg_temp' AS $fn$
DECLARE
    refresh boolean;
    related uuid[];
BEGIN
    SELECT bool_or(lodge_private.rule_reads_change(r.definition, p_kind, p_old, p_new, false))
      INTO refresh
      FROM public.access_rules r
     WHERE r.project_id = p_project AND r.enabled AND r.kind = 'grant'
       AND p_kind = ANY(r.watch_kinds);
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

-- Readers serve a record's committed requirement while it is recomputed, but
-- a copy or derivation freezes the requirement into a new artifact, which a
-- later reclassification of the source does not revisit. So this refuses
-- while the source's classification is still in flight: the record is held,
-- the record itself is queued for a re-check (a dependent scan queues reached
-- records instead of holding them since this migration), a rule that selects
-- it is being applied, or a scan is still finding a write's dependents.
CREATE OR REPLACE FUNCTION lodge_private.assert_complete_access_operations(
    p_project uuid, p_kind text, p_asset uuid, p_properties text[] DEFAULT NULL::text[]
) RETURNS void LANGUAGE plpgsql STABLE
SET search_path TO 'pg_catalog', 'public', 'pg_temp' AS $fn$
DECLARE logical_id uuid;
BEGIN
    logical_id:=coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id=p_project AND asset_kind=p_kind AND asset_id=p_asset),p_asset);
    IF EXISTS(SELECT 1 FROM public.access_rules r WHERE r.project_id=p_project
        AND r.enabled AND r.kind='classification' AND ((r.applied_version<>r.version AND NOT r.pending_widens) OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans scan WHERE scan.rule_id=r.id))
        AND coalesce(r.definition->>'target','record')='record'
        AND (r.definition #> '{selector,asset_kinds}') ? p_kind
        AND (p_properties IS NULL OR coalesce(jsonb_array_length(r.definition->'properties'),0)=0
            OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(r.definition->'properties') AS properties(value)
                WHERE CASE WHEN p_kind='datatable' THEN lower(properties.value) ELSE properties.value END=ANY(p_properties))))
       OR EXISTS(SELECT 1 FROM public.access_work w WHERE w.project_id=p_project
        AND w.kind='record' AND w.asset_kind=p_kind AND w.status IN ('queued','running')
        AND w.payload ? 'reached' AND w.target_id IN (p_asset::text, logical_id::text))
       OR EXISTS(SELECT 1 FROM lodge_private.access_record_holds h
        LEFT JOIN public.access_rules r ON r.id=h.rule_id AND r.project_id=h.project_id
        WHERE h.project_id=p_project AND h.target_kind=p_kind AND h.target_id=logical_id
          AND (p_properties IS NULL OR r.id IS NULL
            OR coalesce(jsonb_array_length(r.definition->'properties'),0)=0
            OR EXISTS(SELECT 1 FROM jsonb_array_elements_text(r.definition->'properties') AS properties(value)
                WHERE CASE WHEN p_kind='datatable' THEN lower(properties.value) ELSE properties.value END=ANY(p_properties)))) THEN
        RAISE EXCEPTION 'Input access classification is still applying' USING ERRCODE='55000';
    END IF;
END
$fn$;

-- An operation on a record is decided by the record's committed requirement.
-- A rule being applied elsewhere in the project no longer refuses it; only
-- the record's own hold does, and never for the transaction that placed it.
CREATE OR REPLACE FUNCTION public.lodge_denied_access_operations(
    p_project uuid, p_kind text, p_ids uuid[], p_operation text
) RETURNS TABLE(target_id uuid, property_name text) LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public', 'pg_temp' AS $fn$
BEGIN
    IF p_operation IS NULL OR p_operation NOT IN ('read','write','export','embed','agent','aggregate')
       OR lodge_private.access_asset_table(p_kind) IS NULL THEN
        RAISE EXCEPTION 'unsupported access operation' USING ERRCODE='23514';
    END IF;
    IF NOT public.lodge_has_access_principal() OR NOT EXISTS (
        SELECT 1 FROM public.projects p WHERE p.id=p_project AND (p.tenant_id IS NULL OR
            p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
    ) THEN
        RETURN QUERY SELECT DISTINCT requested,''::text FROM unnest(p_ids) requested;
        RETURN;
    END IF;
    RETURN QUERY
    WITH targets AS MATERIALIZED (
        SELECT DISTINCT requested AS id,coalesce(i.logical_asset_id,requested) AS logical_id
        FROM unnest(p_ids) requested LEFT JOIN lodge_private.asset_access_instances i
          ON i.project_id=p_project AND i.asset_kind=p_kind AND i.asset_id=requested
    )
    SELECT t.id,''::text FROM targets t WHERE EXISTS (
        SELECT 1 FROM lodge_private.access_record_holds h WHERE h.project_id=p_project
          AND h.target_kind=p_kind AND h.target_id=t.logical_id AND p_operation=ANY(h.operations)
          AND NOT coalesce(h.writer_xact = pg_current_xact_id_if_assigned(), false)
    )
    UNION SELECT t.id,r.property_name FROM targets t
    JOIN lodge_private.operation_rule_contributions r ON r.project_id=p_project
        AND r.target_kind=p_kind AND r.target_id=t.logical_id AND r.operation=p_operation
    WHERE NOT EXISTS (SELECT 1 FROM public.principal_visible_tuples v WHERE true
        AND v.tuple_id=r.tuple_id AND v.principal_kind=current_setting('lodge.principal_kind',true)
        AND v.principal_id=current_setting('lodge.principal_id',true));
END
$fn$;

-- Refreshes that can change what someone sees: a person's grants, and a
-- record a write reached. The worker leases these after held records and
-- ahead of re-checks of records whose own update no rule reads.
CREATE INDEX ix_access_work_urgent ON public.access_work(created_at)
    WHERE status = 'queued' AND (kind = 'principal' OR (kind = 'record' AND payload ? 'reached'));
