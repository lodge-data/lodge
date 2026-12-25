-- Approval and publication compare opaque selected private-value hashes.
-- Private values are hydrated only inside the reviewed owner worker.
CREATE FUNCTION lodge_private.aggregate_protected_values_snapshot(p_project uuid,p_kind text,
    p_asset uuid,p_properties text[]) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(jsonb_agg(jsonb_build_object(
        'property',v.property_name,
        'field',CASE WHEN v.property_name='__lodge_context_summary__' THEN 'context_summary' ELSE v.property_name END,
        'tuple',v.access_tuple_id,
        'value_sha256',encode(public.digest(convert_to(v.value::text,'UTF8'),'sha256'),'hex'))
        ORDER BY v.property_name COLLATE "C"),'[]'::jsonb)
    FROM public.entity_restricted_properties v WHERE v.project_id=p_project
        AND ((p_kind='entity' AND v.entity_id=p_asset AND v.relationship_id IS NULL)
            OR (p_kind='relationship' AND v.entity_id IS NULL AND v.relationship_id=p_asset))
        AND (v.property_name=ANY(p_properties)
            OR (v.property_name='__lodge_context_summary__' AND 'context_summary'=ANY(p_properties)))
$fn$;

CREATE FUNCTION lodge_private.aggregate_table_row_rule_state(p_project uuid,p_table uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(jsonb_agg(jsonb_build_object('id',r.id,'version',r.version,
        'definition_sha256',encode(public.digest(convert_to(r.definition::text,'UTF8'),'sha256'),'hex'),
        'certificate_version',applied.applied_version,'transaction_id',applied.transaction_id,
        'ready',applied.applied_version=r.version AND applied.transaction_id=t.live_transaction_id)
        ORDER BY r.id),'[]'::jsonb)
    FROM public.data_tables t JOIN public.access_rules r ON r.project_id=t.project_id
    LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=t.project_id
        AND i.asset_kind='datatable' AND i.asset_id=t.id
    LEFT JOIN lodge_private.table_row_rule_targets applied ON applied.project_id=t.project_id
        AND applied.table_id=t.id AND applied.rule_id=r.id
    WHERE t.project_id=p_project AND t.id=p_table AND r.enabled AND r.kind='classification'
        AND r.definition->>'target'='table_rows'
        AND (r.definition->>'table_id')::uuid=coalesce(i.logical_asset_id,t.id)
$fn$;

DO $current_selected_sources$
DECLARE definition text; before text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.aggregate_manifest_current(uuid,jsonb)'::regprocedure);
    IF position('lodge_private.access_field_sources' in definition)=0 THEN
        before:=definition;
        definition:=replace(definition,'lodge_private.property_rule_contributions','lodge_private.access_field_sources');
        IF definition=before THEN RAISE EXCEPTION 'Aggregate field-source inventory changed'; END IF;
    END IF;
    IF position('AND property_name=ANY(CASE WHEN item' in definition)=0 THEN
        before:=definition;
        definition:=replace(definition,'AND property_name=ANY(properties)',
            'AND property_name=ANY(CASE WHEN item->>''kind''=''datatable'' THEN ARRAY(SELECT lower(unnest(properties))) ELSE properties END)');
        IF definition=before THEN RAISE EXCEPTION 'Aggregate field-name inventory changed'; END IF;
    END IF;
    before:=definition;
    definition:=replace(definition,
        'IF field_requirements IS DISTINCT FROM item->''field_requirements'' THEN RETURN false; END IF;',
        'IF field_requirements IS DISTINCT FROM item->''field_requirements'' THEN RETURN false; END IF;
        IF lodge_private.aggregate_protected_values_snapshot(p_project,item->>''kind'',identifier,properties)
            IS DISTINCT FROM item->''protected_values'' THEN RETURN false; END IF;
        IF item->>''kind''=''datatable'' AND lodge_private.aggregate_table_row_rule_state(p_project,identifier)
            IS DISTINCT FROM item->''row_rules'' THEN RETURN false; END IF;');
    IF definition=before THEN RAISE EXCEPTION 'Aggregate selected-data inventory changed'; END IF;
    EXECUTE definition;
END
$current_selected_sources$;
REVOKE ALL ON FUNCTION lodge_private.aggregate_protected_values_snapshot(uuid,text,uuid,text[]),
    lodge_private.aggregate_table_row_rule_state(uuid,uuid) FROM PUBLIC;
