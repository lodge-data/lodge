-- Exact caller-supplied identifiers remain usable when unrelated entity fields
-- are protected. Return only matching base-record IDs, never claim values.
CREATE FUNCTION lodge_matching_manual_entities(p_project uuid,p_type text,p_names text[],
    p_values text[],p_branch uuid)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE candidate uuid;
BEGIN
    IF cardinality(p_names) NOT BETWEEN 1 AND 10
       OR cardinality(p_names) IS DISTINCT FROM cardinality(p_values)
       OR NOT public.lodge_has_access_principal()
       OR NOT lodge_private.transfer_principal_current(p_project)
       OR NOT EXISTS(SELECT 1 FROM public.projects p WHERE p.id=p_project
         AND (p.tenant_id IS NULL OR p.tenant_id=nullif(current_setting('lodge.tenant_id',true),'')::uuid)) THEN
        RAISE EXCEPTION 'The selected content is not available' USING ERRCODE='42501';
    END IF;
    IF p_branch IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.project_branches b
        WHERE b.id=p_branch AND b.project_id=p_project) THEN
        RAISE EXCEPTION 'The selected content is not available' USING ERRCODE='42501';
    END IF;
    FOR candidate IN SELECT DISTINCT c.entity_id FROM public.entity_identifier_claims c
        JOIN public.entities e ON e.id=c.entity_id AND e.project_id=p_project
        JOIN unnest(p_names,p_values) requested(namespace,value)
          ON requested.namespace=c.namespace_name AND requested.value=c.normalized_value
        WHERE c.project_id=p_project AND c.entity_type_name=p_type
          AND e.entity_type=p_type AND e.archived_at IS NULL AND c.revoked_at IS NULL
          AND __CLAIM_SCOPE__
    LOOP
        PERFORM public.lodge_admitted_tuple_evidence(p_project,'entity',candidate,'read','{}');
        RETURN NEXT candidate;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_matching_manual_entities(uuid,text,text[],text[],uuid) FROM PUBLIC;
DO $grants$ BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_matching_manual_entities(uuid,text,text[],text[],uuid) TO lodge_app;
    END IF;
END $grants$;
