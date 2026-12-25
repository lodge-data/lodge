-- Classification is a shared logical floor. An unchanged Main row can acquire
-- different relationship or identity inputs in a branch without being copied.
-- Hidden, recoverable branch data retains its restrictions; archiving a branch
-- is not a declassification operation. Promoted branches are already Main.
CREATE FUNCTION lodge_private.access_evaluation_contexts(p_project uuid,p_kind text,p_asset uuid)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source_table text:=lodge_private.access_asset_table(p_kind); source record; main_predicate text;
BEGIN
    IF source_table IS NULL THEN RETURN; END IF;
    main_predicate:=CASE WHEN source_table=ANY(%LAYERED_TABLES%)
        THEN %MAIN_LAYERED% ELSE %MAIN_UNLAYERED% END;
    EXECUTE format('SELECT (to_jsonb(r)->>''project_branch_id'')::uuid AS branch_id,(%s) AS main_owned '
        'FROM public.%I r JOIN public.projects p ON p.id=r.project_id '
        'WHERE r.id=$1 AND r.project_id=$2 AND r.tenant_id IS NOT DISTINCT FROM p.tenant_id',
        main_predicate,source_table) INTO source USING p_asset,p_project;
    IF source.main_owned IS NULL THEN RETURN; END IF;
    IF source_table=ANY(%UNBRANCHED_TABLES%) THEN RETURN NEXT NULL; RETURN; END IF;
    IF NOT source.main_owned THEN RETURN NEXT source.branch_id; RETURN; END IF;
    RETURN NEXT NULL;
    RETURN QUERY SELECT branch.id FROM public.project_branches branch
        WHERE branch.project_id=p_project AND branch.purpose='user' AND branch.merged_at IS NULL
            AND NOT EXISTS(SELECT 1 FROM public.project_main_members member WHERE member.branch_id=branch.id)
            AND NOT EXISTS(SELECT 1 FROM public.project_branch_changes change
                WHERE change.branch_id=branch.id AND change.project_id=p_project
                    AND change.resource_kind=p_kind AND change.logical_resource_id=p_asset)
        ORDER BY branch.id;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.access_evaluation_contexts(uuid,text,uuid) FROM PUBLIC;
