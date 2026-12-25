CREATE FUNCTION lodge_private.marking_locator_property(p_locator jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT btrim(p_locator->>key) FROM unnest(ARRAY['property_name','property','column_name','column','field'])
        WITH ORDINALITY keys(key,n) WHERE jsonb_typeof(p_locator->key)='string' AND btrim(p_locator->>key)<>''
        ORDER BY n LIMIT 1
$fn$;
CREATE FUNCTION lodge_private.marking_source_survives(p_source uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM lodge_private.steward_markings a
        LEFT JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
        WHERE a.id=p_source AND (a.removed_at IS NULL OR (p.origin IN ('manual','import','column') AND EXISTS(
            SELECT 1 FROM lodge_private.sealed_requirements s WHERE s.project_id=a.project_id
              AND s.target_kind=a.target_kind AND s.target_id=a.target_id AND s.property_name=a.property_name
              AND s.key_id=a.key_id AND s.operation=ANY(a.operations) AND NOT s.control_only AND s.removed_at IS NULL))))
$fn$;
CREATE FUNCTION lodge_private.marking_original_source(p_source uuid) RETURNS uuid
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source uuid:=p_source; visited uuid[]:='{}'::uuid[]; parent uuid; origin text;
BEGIN
    LOOP
        IF source IS NULL OR source=ANY(visited) OR cardinality(visited)>=1000 THEN RETURN NULL; END IF;
        visited:=array_append(visited,source);
        SELECT p.parent_source_id,p.origin INTO parent,origin FROM lodge_private.marking_source_provenance p
            WHERE p.source_id=source;
        IF NOT FOUND THEN RETURN NULL; END IF;
        IF origin IN ('manual','import','column') THEN RETURN source; END IF;
        source:=parent;
    END LOOP;
END
$fn$;
CREATE FUNCTION lodge_private.robot_marking_source_current(p_source uuid,p_require_propagation boolean DEFAULT true) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE current_source uuid:=p_source; visited uuid[]:='{}'::uuid[]; saved record; valid boolean;
BEGIN
    LOOP
        IF current_source=ANY(visited) OR cardinality(visited)>=1000 THEN RETURN false; END IF;
        visited:=array_append(visited,current_source);
        SELECT a.*,p.origin,p.parent_source_id INTO saved FROM lodge_private.steward_markings a
            JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
            WHERE a.id=current_source AND lodge_private.marking_source_survives(a.id);
        IF NOT FOUND THEN RETURN false; END IF;
        IF saved.origin IN ('manual','import','column') AND EXISTS(
            SELECT 1 FROM lodge_private.sealed_requirements floor WHERE floor.project_id=saved.project_id
              AND floor.key_id=saved.key_id AND floor.target_kind=saved.target_kind AND floor.target_id=saved.target_id
              AND floor.property_name=saved.property_name AND floor.removed_at IS NULL
              AND ((floor.operation=ANY(saved.operations) AND NOT floor.control_only)
                  OR (cardinality(saved.operations)=0 AND floor.control_only AND floor.assignment_id=saved.id))) THEN
            RETURN (cardinality(visited)>1 OR EXISTS(SELECT 1 FROM lodge_private.marking_source_transfers
                WHERE copied_source_id=current_source)) AND (NOT p_require_propagation OR EXISTS(
                SELECT 1 FROM public.access_keys WHERE id=saved.key_id AND propagates));
        END IF;
        IF EXISTS(SELECT 1 FROM lodge_private.marking_source_transfers WHERE copied_source_id=current_source) THEN
            SELECT t.source_id INTO current_source FROM lodge_private.marking_source_transfers t
            JOIN lodge_private.steward_markings parent ON parent.id=t.source_id
            WHERE t.copied_source_id=current_source AND parent.project_id=saved.project_id
                AND parent.key_id=saved.key_id AND parent.target_kind=saved.target_kind
                AND parent.property_name=saved.property_name
                AND lodge_private.marking_source_survives(parent.id);
            IF NOT FOUND THEN RETURN false; END IF;
            CONTINUE;
        END IF;
        IF saved.origin IN ('manual','import','column') THEN
            RETURN cardinality(visited)>1 AND (NOT p_require_propagation OR EXISTS(
                SELECT 1 FROM public.access_keys WHERE id=saved.key_id AND propagates));
        END IF;
        SELECT EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance s
        JOIN lodge_private.steward_markings a ON a.id=s.source_id AND a.removed_at IS NULL
        JOIN public.access_keys k ON k.id=a.key_id AND k.project_id=a.project_id AND (NOT p_require_propagation OR k.propagates)
        JOIN lodge_private.marking_source_provenance parent ON parent.source_id=s.parent_source_id
            AND parent.marking_id=s.marking_id
        JOIN lodge_private.steward_markings p ON p.id=parent.source_id AND lodge_private.marking_source_survives(p.id)
        JOIN public.access_keys parent_key ON parent_key.id=p.key_id AND parent_key.project_id=p.project_id
            AND parent_key.sealed=k.sealed
        JOIN public.projects ap ON ap.id=a.project_id JOIN public.projects pp ON pp.id=p.project_id
            AND pp.tenant_id IS NOT DISTINCT FROM ap.tenant_id
        JOIN public.asset_edges e ON e.id=s.source_edge_id AND e.tenant_id IS NOT DISTINCT FROM ap.tenant_id
        WHERE s.source_id=current_source AND s.origin IN ('inherited','derived','reconciled')
          AND (s.marking_id=a.key_id OR EXISTS(SELECT 1 FROM lodge_private.legacy_marking_keys m
              WHERE m.project_id=a.project_id AND m.marking_id=s.marking_id AND a.key_id IN(m.plain_key,m.sealed_key)))
          AND (parent.marking_id=p.key_id OR EXISTS(SELECT 1 FROM lodge_private.legacy_marking_keys m
              WHERE m.project_id=p.project_id AND m.marking_id=parent.marking_id AND p.key_id IN(m.plain_key,m.sealed_key)))
          AND p.target_kind IN ('entity','relationship') AND a.target_kind IN ('entity','relationship')
          AND ((p.property_name='' AND a.property_name='') OR (p.property_name<>''
              AND (lodge_private.marking_locator_property(e.locator) IS NULL
                  OR lodge_private.marking_locator_property(e.locator)=p.property_name)
              AND a.property_name=coalesce(lodge_private.marking_locator_property(e.downstream_locator),'')))
          AND e.upstream_kind=p.target_kind AND e.downstream_kind=a.target_kind
          AND coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances i
              WHERE i.project_id=p.project_id AND i.asset_kind=p.target_kind AND i.asset_id=e.upstream_id),e.upstream_id)=p.target_id
          AND coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances i
              WHERE i.project_id=a.project_id AND i.asset_kind=a.target_kind AND i.asset_id=e.downstream_id),e.downstream_id)=a.target_id)
        INTO valid;
        IF NOT valid THEN RETURN false; END IF;
        current_source:=saved.parent_source_id;
    END LOOP;
END
$fn$;

CREATE FUNCTION lodge_private.robot_marking_projection(p_project uuid,p_kind text,p_target uuid,
    p_property text,p_source_kind text,p_source uuid,p_key uuid,p_operation text) RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM lodge_private.steward_markings a WHERE a.id=p_source
        AND a.project_id=p_project AND a.target_kind=p_kind AND a.target_id=p_target
        AND a.property_name=p_property AND a.key_id=p_key
        AND EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p WHERE p.source_id=a.id AND p.verified_at IS NOT NULL)
        AND p_source_kind=CASE WHEN p_operation='read' THEN 'direct' ELSE 'steward' END
        AND lodge_private.robot_marking_source_current(a.id))
$fn$;

-- Only the exact registered robot source avoids becoming an independent human
-- seal. Every unrelated source and every other sealed key still enters capture.
DO $robot_seal$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.capture_sealed_requirement()'::regprocedure);
    changed:=replace(definition,'AND k.sealed AND k.project_id=NEW.project_id',
        'AND k.sealed AND k.project_id=NEW.project_id AND NOT lodge_private.robot_marking_projection(
            NEW.project_id,NEW.target_kind,NEW.target_id,property_name,to_jsonb(NEW)->>''source_kind'',
            (to_jsonb(NEW)->>''source_id'')::uuid,k.id,operation)');
    IF changed=definition THEN RAISE EXCEPTION 'Sealed source capture inventory changed'; END IF;
    EXECUTE changed;
END
$robot_seal$;

CREATE FUNCTION lodge_private.retract_marking_source(p_source uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE a lodge_private.steward_markings%ROWTYPE; origin text; verified timestamptz;
BEGIN
    SELECT * INTO a FROM lodge_private.steward_markings WHERE id=p_source;
    IF NOT FOUND THEN RETURN false; END IF;
    IF NOT pg_try_advisory_xact_lock(hashtextextended(a.project_id::text,1963)) THEN
        RAISE EXCEPTION 'Marking source is busy. Retry the transaction.' USING ERRCODE='55P03';
    END IF;
    SELECT p.origin,p.verified_at INTO origin,verified FROM lodge_private.marking_source_provenance p WHERE p.source_id=p_source;
    IF origin IS NULL OR origin NOT IN ('inherited','derived','reconciled') THEN
        RAISE EXCEPTION 'Only an exact robot-owned marking source may be retracted' USING ERRCODE='42501';
    END IF;
    IF verified IS NULL THEN
        RAISE EXCEPTION 'The saved robot source is unresolved and requires review' USING ERRCODE='42501';
    END IF;
    IF lodge_private.robot_marking_source_current(p_source) THEN
        RAISE EXCEPTION 'A current robot source cannot be retracted by maintenance' USING ERRCODE='42501';
    END IF;
    SELECT * INTO a FROM lodge_private.steward_markings WHERE id=p_source FOR UPDATE NOWAIT;
    IF a.removed_at IS NOT NULL THEN RETURN false; END IF;
    PERFORM lodge_private.project_steward_marking(a.id,false);
    -- A source can lose its content support while its separately authenticated
    -- removal control still owns the saved assignment and its private evidence.
    IF EXISTS(SELECT 1 FROM lodge_private.sealed_requirements f
        WHERE f.assignment_id=a.id AND f.control_only AND f.removed_at IS NULL) THEN RETURN false; END IF;
    UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp() WHERE id=a.id;
    DELETE FROM lodge_private.access_record_holds WHERE project_id=a.project_id AND target_kind=a.target_kind
        AND target_id=a.target_id AND source_kind='maintenance' AND rule_id=a.id
        AND instance_id='00000000-0000-0000-0000-000000000000';
    INSERT INTO lodge_private.marking_retirement_evidence(project_id,source_kind,source_id,source_snapshot,canonical_id)
    VALUES(a.project_id,'robot_retraction',a.id,jsonb_build_object('assignment',to_jsonb(a),
        'provenance',(SELECT to_jsonb(p) FROM lodge_private.marking_source_provenance p WHERE p.source_id=a.id)),a.id)
    ON CONFLICT DO NOTHING;
    RETURN true;
END
$fn$;

CREATE FUNCTION lodge_private.reconcile_marking_sources(p_project uuid,p_limit integer DEFAULT 200)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source uuid; removed integer:=0;
BEGIN
    IF p_limit NOT BETWEEN 1 AND 1000 THEN RAISE EXCEPTION 'Invalid reconciliation batch'; END IF;
    FOR source IN SELECT a.id FROM lodge_private.steward_markings a
        JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
        WHERE a.project_id=p_project AND a.removed_at IS NULL AND p.verified_at IS NOT NULL AND p.origin IN ('inherited','derived','reconciled')
            AND NOT lodge_private.robot_marking_source_current(a.id) ORDER BY a.id LIMIT p_limit
    LOOP
        IF lodge_private.retract_marking_source(source) THEN removed:=removed+1; END IF;
    END LOOP;
    RETURN removed;
END
$fn$;

CREATE FUNCTION lodge_private.marking_target_project(p_kind text,p_target uuid,p_tenant uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source_table text:=lodge_private.access_asset_table(p_kind); owning uuid; tenant uuid; candidates uuid[];
BEGIN
    IF source_table IS NULL THEN RAISE EXCEPTION 'Unsupported saved marking target' USING ERRCODE='23514'; END IF;
    EXECUTE format('SELECT project_id,tenant_id FROM public.%I WHERE id=$1',source_table)
        INTO owning,tenant USING p_target;
    IF owning IS NOT NULL THEN
        IF tenant IS DISTINCT FROM p_tenant OR NOT EXISTS(SELECT 1 FROM public.projects p
            WHERE p.id=owning AND p.tenant_id IS NOT DISTINCT FROM p_tenant) THEN
            RAISE EXCEPTION 'Saved marking target ownership is inconsistent' USING ERRCODE='23514';
        END IF;
        RETURN owning;
    END IF;
    SELECT array_agg(DISTINCT project_id) INTO candidates FROM (
        SELECT project_id FROM lodge_private.asset_access_instances WHERE asset_kind=p_kind AND asset_id=p_target
        UNION SELECT project_id FROM lodge_private.history_access_sources WHERE asset_kind=p_kind AND asset_id=p_target
    ) sources JOIN public.projects p ON p.id=sources.project_id WHERE p.tenant_id IS NOT DISTINCT FROM p_tenant;
    IF coalesce(cardinality(candidates),0)<>1 THEN
        RAISE EXCEPTION 'Saved marking target has no unique source project: % %',p_kind,p_target USING ERRCODE='23514';
    END IF;
    RETURN candidates[1];
END
$fn$;

CREATE FUNCTION lodge_private.verify_marking_source_registration(p_source uuid) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE a lodge_private.steward_markings%ROWTYPE;
BEGIN
    SELECT * INTO STRICT a FROM lodge_private.steward_markings WHERE id=p_source;
    IF NOT pg_try_advisory_xact_lock(hashtextextended(a.project_id::text,1963)) THEN
        RAISE EXCEPTION 'Marking source is busy. Retry the review.' USING ERRCODE='55P03';
    END IF;
    PERFORM 1 FROM lodge_private.steward_markings WHERE id=p_source FOR UPDATE NOWAIT;
    IF NOT lodge_private.robot_marking_source_current(p_source) THEN
        RAISE EXCEPTION 'Exact current robot source evidence is unresolved' USING ERRCODE='42501';
    END IF;
    UPDATE lodge_private.marking_source_provenance SET verified_at=clock_timestamp() WHERE source_id=p_source;
    PERFORM lodge_private.project_steward_marking(p_source,true);
    DELETE FROM lodge_private.access_record_holds WHERE project_id=a.project_id AND target_kind=a.target_kind
      AND target_id=a.target_id AND source_kind='maintenance' AND rule_id=a.id
      AND instance_id='00000000-0000-0000-0000-000000000000';
END
$fn$;
CREATE FUNCTION lodge_private.assert_legacy_marking_sources_ready() RETURNS void
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp SET timezone='UTC' AS $fn$
BEGIN
    IF EXISTS(
        WITH originals AS (
            SELECT 'vocabulary' AS kind,id,to_jsonb(m) AS body FROM public.access_markings m
            UNION ALL SELECT 'authority',id,to_jsonb(a) FROM public.access_marking_authorities a
            UNION ALL SELECT 'clearance',id,to_jsonb(e) FROM public.access_marking_eligibilities e
            UNION ALL SELECT 'assignment',id,to_jsonb(a) FROM public.access_marking_assignments a
        ), saved AS (
            SELECT source_kind AS kind,source_id AS id,source_snapshot AS body
            FROM lodge_private.marking_retirement_evidence
            WHERE (project_id IS NULL AND source_kind IN ('vocabulary','authority','clearance'))
               OR source_kind='assignment'
        )
        SELECT 1 FROM originals o FULL JOIN saved s USING(kind,id)
        WHERE o.body IS DISTINCT FROM s.body
    ) THEN
        RAISE EXCEPTION 'Original marking decisions changed after source capture' USING ERRCODE='23514';
    END IF;
    IF EXISTS(
        SELECT 1 FROM public.data_tables t CROSS JOIN LATERAL jsonb_array_elements(t.columns::jsonb) c
        CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(c.value->'access_markings','[]'::jsonb)) r
        CROSS JOIN LATERAL lodge_private.marking_key_aliases(t.project_id,ARRAY[r.value]) mapped
        WHERE mapped.key_id IS NULL
    ) THEN
        RAISE EXCEPTION 'Original column marking sources changed after capture' USING ERRCODE='23514';
    END IF;
    IF EXISTS(
        WITH live AS (
            SELECT t.id AS table_id,c.value AS column_value,m.marking_id
            FROM public.data_tables t CROSS JOIN LATERAL jsonb_array_elements(t.columns::jsonb) c
            CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(c.value->'access_markings','[]'::jsonb)) r
            JOIN lodge_private.legacy_marking_keys m ON m.project_id=t.project_id AND m.marking_id::text=lower(r.value)
        ), saved AS (
            SELECT t.id AS table_id,e.source_snapshot->'column' AS column_value,
                (e.source_snapshot->>'marking_id')::uuid AS marking_id
            FROM lodge_private.marking_retirement_evidence e JOIN public.data_tables t
              ON t.id=(e.source_snapshot->'table'->>'id')::uuid AND t.project_id=e.project_id
            WHERE e.source_kind='column'
        )
        SELECT 1 FROM live l FULL JOIN saved s ON l.table_id=s.table_id
            AND l.marking_id=s.marking_id AND l.column_value->>'name'=s.column_value->>'name'
        WHERE l.column_value IS DISTINCT FROM s.column_value
    ) THEN
        RAISE EXCEPTION 'Original column marking sources changed after capture' USING ERRCODE='23514';
    END IF;
    IF EXISTS(SELECT 1 FROM public.access_marking_assignments old LEFT JOIN lodge_private.marking_source_provenance p
        ON p.source_id=old.id WHERE p.source_id IS NULL)
       OR EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p
         JOIN lodge_private.steward_markings a ON a.id=p.source_id AND a.removed_at IS NULL
         WHERE p.origin IN ('inherited','derived','reconciled') AND p.verified_at IS NULL)
       OR EXISTS(SELECT 1 FROM lodge_private.access_record_holds h JOIN lodge_private.marking_source_provenance p
           ON p.source_id=h.rule_id WHERE h.source_kind='maintenance') THEN
        RAISE EXCEPTION 'Saved marking sources still require exact source reconciliation or authorized removal'
            USING ERRCODE='23514';
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.robot_marking_source_current(uuid,boolean),
    lodge_private.marking_original_source(uuid),
    lodge_private.marking_source_survives(uuid),
    lodge_private.marking_locator_property(jsonb),
    lodge_private.robot_marking_projection(uuid,text,uuid,text,text,uuid,uuid,text),
    lodge_private.retract_marking_source(uuid),lodge_private.reconcile_marking_sources(uuid,integer),
    lodge_private.verify_marking_source_registration(uuid),lodge_private.assert_legacy_marking_sources_ready(),
    lodge_private.marking_target_project(text,uuid,uuid) FROM PUBLIC;
