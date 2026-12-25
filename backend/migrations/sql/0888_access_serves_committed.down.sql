DROP INDEX public.ix_access_work_urgent;
-- Restores the definitions 0887 replaced.
CREATE OR REPLACE FUNCTION lodge_private.invalidate_rule_dependents(p_project uuid, p_kind text, p_old jsonb, p_new jsonb, p_seeds jsonb)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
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
$function$

;

CREATE OR REPLACE FUNCTION lodge_private.assert_complete_access_operations(p_project uuid, p_kind text, p_asset uuid, p_properties text[] DEFAULT NULL::text[])
 RETURNS void
 LANGUAGE plpgsql
 STABLE
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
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
$function$

;

CREATE OR REPLACE FUNCTION public.lodge_denied_access_operations(p_project uuid, p_kind text, p_ids uuid[], p_operation text)
 RETURNS TABLE(target_id uuid, property_name text)
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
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
    ), pending AS MATERIALIZED (
        SELECT EXISTS (SELECT 1 FROM public.access_rules r WHERE r.project_id=p_project
            AND r.enabled AND r.kind='classification' AND ((r.applied_version<>r.version AND NOT r.pending_widens) OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans scan WHERE scan.rule_id=r.id
                AND (pg_current_xact_id_if_assigned() IS NULL
                  OR scan.writer_xact<pg_current_xact_id_if_assigned()
                  OR scan.writer_xact>pg_current_xact_id_if_assigned())))
            AND coalesce(r.definition->>'target','record')='record'
            AND (r.definition #> '{selector,asset_kinds}') ? p_kind
            AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? p_operation)) AS blocked
    )
    SELECT t.id,''::text FROM targets t,pending p WHERE p.blocked OR EXISTS (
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
$function$

;

CREATE OR REPLACE FUNCTION public.lodge_pending_access_projects()
 RETURNS SETOF uuid
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
    SELECT DISTINCT r.project_id FROM public.access_rules r JOIN public.projects p ON p.id=r.project_id
    WHERE r.enabled AND r.kind='classification' AND (r.applied_version<>r.version AND NOT r.pending_widens)
      AND coalesce(r.definition->>'target','record')='record'
      AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? 'read')
      AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
    UNION
    SELECT r.project_id FROM (
        WITH RECURSIVE scanning(rule_id) AS (
            (SELECT rule_id FROM lodge_private.access_dependent_scans
             ORDER BY rule_id LIMIT 1)
            UNION ALL
            SELECT (SELECT s.rule_id FROM lodge_private.access_dependent_scans s
                    WHERE s.rule_id > scanning.rule_id ORDER BY s.rule_id LIMIT 1)
            FROM scanning WHERE scanning.rule_id IS NOT NULL)
        SELECT rule_id FROM scanning WHERE rule_id IS NOT NULL
          AND (pg_current_xact_id_if_assigned() IS NULL
            OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans own
                       WHERE own.rule_id=scanning.rule_id
                         AND own.writer_xact<pg_current_xact_id_if_assigned())
            OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans own
                       WHERE own.rule_id=scanning.rule_id
                         AND own.writer_xact>pg_current_xact_id_if_assigned()))) scanning
    JOIN public.access_rules r ON r.id=scanning.rule_id JOIN public.projects p ON p.id=r.project_id
    WHERE r.enabled AND r.kind='classification'
      AND coalesce(r.definition->>'target','record')='record'
      AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? 'read')
      AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
$function$

;


CREATE OR REPLACE FUNCTION lodge_private.network_binary_pending(p_project uuid, p_kind text)
 RETURNS boolean
 LANGUAGE sql
 STABLE
 SET search_path TO 'pg_catalog', 'public', 'pg_temp'
AS $function$
    SELECT EXISTS(SELECT 1 FROM public.access_rules rule
        WHERE rule.project_id=p_project AND rule.enabled AND rule.kind='classification'
          AND ((rule.applied_version<>rule.version AND NOT rule.pending_widens) OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans scan WHERE scan.rule_id=rule.id))
          AND coalesce(rule.definition->>'target','record')='record'
          AND (rule.definition #> '{selector,asset_kinds}') ? p_kind
          AND (NOT rule.definition ? 'operations'
               OR (rule.definition->'operations') ?| ARRAY['read','aggregate','embed']))
$function$

;
REVOKE ALL ON FUNCTION lodge_private.network_binary_pending(uuid,text) FROM PUBLIC;
