-- Opaque, bounded source descriptions for actual relation reads. No SQL text or
-- content is accepted or returned by these metadata-only receiver helpers.
CREATE FUNCTION lodge_private.pipeline_document_units(p_project uuid,p_document uuid,p_units jsonb)
RETURNS uuid[] LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE unit jsonb; target record; requirements uuid[]:='{}';
BEGIN
    PERFORM public.lodge_admitted_tuple_evidence(p_project,'document',p_document,'read','{}');
    IF jsonb_typeof(p_units) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Selected document units are unavailable' USING ERRCODE='42501';
    END IF;
    FOR unit IN SELECT value FROM jsonb_array_elements(p_units) LOOP
        IF unit->>'kind'='chunk' THEN
            SELECT c.tenant_id,c.access_tuple_id INTO target FROM public.document_chunks c
                WHERE c.id=(unit->>'id')::uuid AND c.document_id=p_document;
        ELSIF unit->>'kind'='element' THEN
            SELECT c.tenant_id,c.access_tuple_id INTO target FROM public.document_elements c
                WHERE c.id=(unit->>'id')::uuid AND c.document_id=p_document;
        ELSE
            RAISE EXCEPTION 'Selected document unit kind is unavailable' USING ERRCODE='42501';
        END IF;
        IF NOT FOUND OR target.tenant_id::text IS DISTINCT FROM current_setting('lodge.tenant_id',true)
            OR (target.access_tuple_id IS NOT NULL AND NOT EXISTS(
                SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project
                    AND v.tuple_id=target.access_tuple_id
                    AND v.principal_kind=current_setting('lodge.principal_kind',true)
                    AND v.principal_id=current_setting('lodge.principal_id',true))) THEN
            RAISE EXCEPTION 'Selected document unit is unavailable' USING ERRCODE='42501';
        END IF;
        requirements:=array_append(requirements,target.access_tuple_id);
    END LOOP;
    RETURN ARRAY(SELECT DISTINCT id FROM unnest(requirements) id WHERE id IS NOT NULL);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.pipeline_document_units(uuid,uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.pipeline_relation_sources(p_project uuid,p_source jsonb)
RETURNS SETOF jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE relation text:=p_source->'sql_scope'->>'relation';
    p_branch uuid:=(p_source->'sql_scope'->>'branch')::uuid;
    projection uuid:=(p_source->'sql_scope'->>'projection')::uuid;
    fields jsonb:=p_source->'sql_scope'->'fields';
    candidate record;
BEGIN
    IF relation IS NULL OR relation NOT IN ('ontology_entities','ontology_relationships','ontology_object_states',
        'ontology_operation_runs','graph_nodes','graph_edges','graph_projection')
        OR (p_source->>'asset_id')::uuid IS DISTINCT FROM p_project
        OR jsonb_typeof(fields) IS DISTINCT FROM 'object'
        OR (p_branch IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.project_branches b
            WHERE b.id=p_branch AND b.project_id=p_project))
        OR (relation LIKE 'graph_%' AND NOT EXISTS(SELECT 1 FROM public.network_graph_projections p
            WHERE p.id=projection AND p.project_id=p_project)) THEN
        RAISE EXCEPTION 'Selected SQL relation is unavailable' USING ERRCODE='42501';
    END IF;
    FOR candidate IN
        SELECT 'entity' AS kind,e.id FROM public.entities e
        WHERE e.project_id=p_project AND e.archived_at IS NULL AND __ENTITY_SCOPE__
          AND (
            relation='ontology_entities'
            OR (relation='ontology_object_states' AND EXISTS(
                SELECT 1 FROM public.ontology_object_states s WHERE s.entity_id=e.id
                    AND s.project_id=p_project AND __STATE_SCOPE__))
            OR (relation IN ('graph_nodes','graph_projection') AND EXISTS(
                SELECT 1 FROM public.network_graph_projection_nodes n
                    WHERE n.projection_id=projection AND n.entity_id=e.id))
            OR (relation IN ('ontology_relationships','graph_edges','graph_projection') AND EXISTS(
                SELECT 1 FROM public.entity_relationships r WHERE r.project_id=p_project
                    AND (r.from_entity_id=e.id OR r.to_entity_id=e.id) AND __RELATIONSHIP_SCOPE__
                    AND (relation='ontology_relationships' OR EXISTS(
                        SELECT 1 FROM public.network_graph_projection_edges g
                            WHERE g.projection_id=projection AND g.relationship_id=r.id))))
          )
        UNION SELECT 'relationship',r.id FROM public.entity_relationships r
            WHERE r.project_id=p_project AND __RELATIONSHIP_SCOPE__
              AND (relation='ontology_relationships' OR (relation IN ('graph_edges','graph_projection')
                AND EXISTS(SELECT 1 FROM public.network_graph_projection_edges g
                    WHERE g.projection_id=projection AND g.relationship_id=r.id)))
        UNION SELECT 'ontology_operation',o.id FROM public.ontology_operation_runs o
            WHERE relation='ontology_operation_runs' AND o.project_id=p_project AND __OPERATION_SCOPE__
    LOOP
        RETURN NEXT jsonb_build_object('asset_kind',candidate.kind,'asset_id',candidate.id,
            'properties',coalesce(fields->candidate.kind,'[]'::jsonb));
    END LOOP;
    IF relation LIKE 'graph_%' THEN
        RETURN NEXT jsonb_build_object('asset_kind','network_graph_projection','asset_id',projection,
            'properties','[]'::jsonb);
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.pipeline_relation_sources(uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.pipeline_expand_sources(p_project uuid,p_sources jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source jsonb; expanded jsonb:='[]';
BEGIN
    IF jsonb_typeof(p_sources) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Selected pipeline sources are unavailable' USING ERRCODE='42501';
    END IF;
    FOR source IN SELECT value FROM jsonb_array_elements(p_sources) LOOP
        IF source->>'asset_kind'='sql_relation' THEN
            expanded:=expanded||coalesce((SELECT jsonb_agg(value)
                FROM lodge_private.pipeline_relation_sources(p_project,source) value),'[]'::jsonb);
        ELSE
            expanded:=expanded||jsonb_build_array(source);
        END IF;
    END LOOP;
    RETURN expanded;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.pipeline_expand_sources(uuid,jsonb) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_pipeline_snapshot_source_evidence(p_project uuid,p_sources jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE expanded jsonb; evidence jsonb; source jsonb; units uuid[]:='{}';
BEGIN
    -- Authenticate even an empty relation before its private metadata scan.
    PERFORM lodge_private.pipeline_snapshot_asset_evidence(p_project,'[]');
    expanded:=lodge_private.pipeline_expand_sources(p_project,p_sources);
    evidence:=lodge_private.pipeline_snapshot_asset_evidence(p_project,expanded);
    FOR source IN SELECT value FROM jsonb_array_elements(expanded) LOOP
        IF source ? 'document_units' THEN
            IF source->>'asset_kind' IS DISTINCT FROM 'document' THEN
                RAISE EXCEPTION 'Selected document source is unavailable' USING ERRCODE='42501';
            END IF;
            units:=units||lodge_private.pipeline_document_units(p_project,(source->>'asset_id')::uuid,
                source->'document_units');
        END IF;
    END LOOP;
    RETURN jsonb_set(evidence,'{read_tuples}',(evidence->'read_tuples')||to_jsonb(units));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_pipeline_snapshot_source_evidence(uuid,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.pipeline_snapshot_asset_evidence(uuid,jsonb) FROM PUBLIC;

-- A row-only selection (COUNT or EXISTS) retains row/metadata floors without
-- requiring unrelated columns. All identity, operation and pending-rule checks
-- stay at the canonical selection boundary.
DO $row_only$
DECLARE definition text; before text:=$guard$(cardinality(p_columns)=0 AND (source.row_count<>0 OR EXISTS(
        SELECT 1 FROM jsonb_array_elements(source.columns::jsonb) c
        WHERE c->>'name' NOT IN ('__row_id','__lodge_access_tuple','__lodge_access_sources',
            '__lodge_managed_cell_fingerprints','__lodge_provider_evidence_refs'))))
        OR $guard$;
BEGIN
    definition:=pg_get_functiondef('lodge_private.table_selection_admit(uuid,uuid,text,text[])'::regprocedure);
    IF position(before in definition)=0 THEN
        RAISE EXCEPTION 'Canonical table selection admission changed';
    END IF;
    EXECUTE replace(definition,before,'');
END
$row_only$;
