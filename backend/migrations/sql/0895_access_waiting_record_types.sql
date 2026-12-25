-- The hidden-records summary also says what type each hidden record is: an
-- entity's type, or the kind of asset for anything else. Names stay out of
-- it: the records are hidden, and anyone who may read access sees this.
DROP FUNCTION public.lodge_access_waiting_sources(uuid);
CREATE FUNCTION public.lodge_access_waiting_sources(p_project uuid)
RETURNS TABLE (rule_id uuid, mapping_id uuid, record_type text, records bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT h.rule_id, s.mapping_id,
        CASE WHEN h.target_kind = 'entity' THEN coalesce(e.entity_type, 'entity')
             ELSE h.target_kind END,
        count(DISTINCT (h.target_kind, h.target_id))
    FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id = h.project_id
        AND p.tenant_id::text = current_setting('lodge.tenant_id', true)
    LEFT JOIN lodge_private.access_hold_sources s ON s.project_id = h.project_id
        AND s.rule_id = h.rule_id AND s.target_kind = h.target_kind
        AND s.instance_id = h.instance_id
    LEFT JOIN public.entities e ON h.target_kind = 'entity' AND e.id = h.target_id
        AND e.project_id = h.project_id
    WHERE h.project_id = p_project AND h.source_kind = 'rule'
    GROUP BY 1, 2, 3
$fn$;
REVOKE ALL ON FUNCTION public.lodge_access_waiting_sources(uuid) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
    GRANT EXECUTE ON FUNCTION public.lodge_access_waiting_sources(uuid) TO lodge_app;
END IF; END $grant$;
