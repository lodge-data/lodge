-- Whether an update only drops the label of a branch that already joined Main.
-- Such a row was read as Main before the update and is after it, so nothing an
-- access rule reads from it changed. Compared from the rows themselves: the
-- compaction marker is a plain setting anyone can turn on, so it proves nothing.
--
-- A rule that names a branch in its own fields does read the label. While the
-- project has one, the update is an ordinary input change.
CREATE FUNCTION lodge_private.is_main_relabel(p_old jsonb, p_new jsonb)
RETURNS boolean LANGUAGE sql STABLE SECURITY INVOKER
SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(
        p_new->>'project_branch_id' IS NULL
        AND coalesce(p_new->>'branch_scope_id','00000000-0000-0000-0000-000000000000')
            ='00000000-0000-0000-0000-000000000000'
        -- The bundle stamp trigger recomputes the access_* columns on every write.
        AND p_old - ARRAY['project_branch_id','branch_scope_id','access_tuple_id',
                'access_tuple_ids','access_resolved']
            = p_new - ARRAY['project_branch_id','branch_scope_id','access_tuple_id',
                'access_tuple_ids','access_resolved']
        AND EXISTS(
            SELECT 1 FROM public.project_main_members m
            WHERE m.branch_id=(p_old->>'project_branch_id')::uuid AND m.state='member'
              AND NOT EXISTS(
                  SELECT 1 FROM public.access_rules r
                  WHERE r.project_id=m.project_id AND r.enabled
                    AND jsonb_path_exists(r.definition,'$.**.path[0] ? (@ == "project_branch_id")')
              )
        ),false)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.is_main_relabel(jsonb,jsonb) FROM PUBLIC;
