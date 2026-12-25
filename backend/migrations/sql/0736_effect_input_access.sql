-- Restore the person whose approval releases the effects, including redelivery.
DO $recovery$
DECLARE definition text;
BEGIN
    definition:=pg_get_functiondef('public.lodge_worker_principal(text,uuid)'::regprocedure);
    IF position('coalesce(r.executed_by, r.proposed_by)' in definition)=0 THEN
        RAISE EXCEPTION 'Operation worker principal recovery inventory changed';
    END IF;
    EXECUTE replace(definition,'coalesce(r.executed_by, r.proposed_by)',
        'coalesce(r.approved_by, r.executed_by, r.proposed_by)');
END
$recovery$;

-- A field-name probe never returns protected values. Both cache reads and the
-- observation RLS use it, so one restricted field cannot hide an open series.
CREATE FUNCTION lodge_hidden_properties(p_kind text,p_ids uuid[])
RETURNS TABLE(target_id uuid,property_name text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT requested.id,r.property_name FROM unnest(p_ids) requested(id)
    LEFT JOIN lodge_private.asset_access_instances i ON i.asset_kind=p_kind AND i.asset_id=requested.id
    JOIN lodge_private.access_field_sources r ON (i.project_id IS NULL OR r.project_id=i.project_id)
        AND r.target_kind=p_kind AND r.target_id=coalesce(i.logical_asset_id,requested.id)
    JOIN public.projects p ON p.id=r.project_id
    WHERE public.lodge_has_access_principal()
      AND (nullif(current_setting('lodge.tenant_id',true),'') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id=nullif(current_setting('lodge.tenant_id',true),'')::uuid)
      AND NOT EXISTS(SELECT 1 FROM public.principal_visible_tuples v
        WHERE v.project_id=r.project_id AND v.tuple_id=r.tuple_id
          AND v.principal_kind=current_setting('lodge.principal_kind',true)
          AND v.principal_id=current_setting('lodge.principal_id',true))
$fn$;
REVOKE ALL ON FUNCTION lodge_hidden_properties(text,uuid[]) FROM PUBLIC;

DROP POLICY lodge_property_mirror_entity_id_read ON entity_timeseries_observations;
CREATE POLICY lodge_property_mirror_entity_id_read ON entity_timeseries_observations AS RESTRICTIVE
FOR SELECT USING (NOT EXISTS(SELECT 1 FROM public.lodge_hidden_properties('entity',ARRAY[entity_id]) h
    WHERE h.property_name=entity_timeseries_observations.property_name));
DROP POLICY lodge_property_mirror_entity_id_read ON entity_timeseries_cache;
CREATE POLICY lodge_property_mirror_entity_id_read ON entity_timeseries_cache AS RESTRICTIVE
FOR SELECT USING (NOT EXISTS(SELECT 1 FROM public.lodge_hidden_properties('entity',ARRAY[entity_id]) h
    WHERE h.property_name=entity_timeseries_cache.property_name));

-- The governed traversal cannot see hidden edges. Compare its exact frontier
-- with a privileged existence probe and return only a completeness boolean.
CREATE FUNCTION lodge_graph_input_complete(p_project uuid,p_frontier uuid[],p_visible uuid[],
    p_direction text,p_types text[],p_statuses text[],p_branch uuid)
RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT public.lodge_has_access_principal() OR p_direction NOT IN ('outgoing','incoming','both')
       OR NOT EXISTS(SELECT 1 FROM public.projects p WHERE p.id=p_project
         AND (p.tenant_id IS NULL OR p.tenant_id=nullif(current_setting('lodge.tenant_id',true),'')::uuid)) THEN
        RETURN false;
    END IF;
    RETURN NOT EXISTS(SELECT 1 FROM public.entity_relationships r
        WHERE r.project_id=p_project AND __RELATIONSHIP_SCOPE__
          AND r.review_status=ANY(p_statuses)
          AND (p_types IS NULL OR r.relationship_type=ANY(p_types))
          AND ((p_direction IN ('outgoing','both') AND r.from_entity_id=ANY(p_frontier))
            OR (p_direction IN ('incoming','both') AND r.to_entity_id=ANY(p_frontier)))
          AND NOT r.id=ANY(p_visible));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_graph_input_complete(uuid,uuid[],uuid[],text,text[],text[],uuid) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_hidden_properties(text,uuid[]) TO lodge_app;
        GRANT EXECUTE ON FUNCTION lodge_graph_input_complete(uuid,uuid[],uuid[],text,text[],text[],uuid) TO lodge_app;
    END IF;
END
$grants$;
