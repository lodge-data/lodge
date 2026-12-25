-- The records a sheet holds back, named, for the person deciding whether to
-- confirm it. Held records read as "not found" to everyone, so only this
-- function can name them. The caller shows them only to someone who may
-- confirm every rule holding them, who could release them anyway.
--
-- ``linked`` is up to 20 live records each held record is linked to (whose
-- account it is). A link to a held record is itself hidden, so only this
-- function can find them; the caller names only those the person may read.
CREATE FUNCTION public.lodge_access_waiting_records(p_project uuid, p_per_source integer)
RETURNS TABLE (
    rule_id uuid, mapping_id uuid, target_kind text, target_id uuid,
    record_type text, name text, created_at timestamptz, updated_at timestamptz,
    linked uuid[]
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    -- At most p_per_source most recently changed records per rule and sheet,
    -- so one large sheet never crowds another out.
    WITH held AS (
    SELECT h.project_id, h.rule_id, s.mapping_id, h.target_kind, h.target_id,
        CASE WHEN h.target_kind = 'entity' THEN coalesce(e.entity_type, 'entity')
             ELSE h.target_kind END AS record_type,
        e.canonical_name, e.created_at, e.updated_at,
        row_number() OVER (PARTITION BY h.rule_id, s.mapping_id
            ORDER BY e.updated_at DESC NULLS LAST, h.target_id) AS position
    FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id = h.project_id
        AND p.tenant_id::text = current_setting('lodge.tenant_id', true)
    LEFT JOIN lodge_private.access_hold_sources s ON s.project_id = h.project_id
        AND s.rule_id = h.rule_id AND s.target_kind = h.target_kind
        AND s.instance_id = h.instance_id
    LEFT JOIN public.entities e ON h.target_kind = 'entity' AND e.id = h.target_id
        AND e.project_id = h.project_id
    WHERE h.project_id = p_project AND h.source_kind = 'rule'
    )
    SELECT h.rule_id, h.mapping_id, h.target_kind, h.target_id, h.record_type,
        h.canonical_name, h.created_at, h.updated_at,
        CASE WHEN h.target_kind = 'entity' THEN ARRAY(
            SELECT DISTINCT o.id
            FROM public.entity_relationships r
            JOIN public.entities o ON o.project_id = h.project_id
                AND o.id = CASE WHEN r.from_entity_id = h.target_id
                    THEN r.to_entity_id ELSE r.from_entity_id END
                AND o.id <> h.target_id AND o.archived_at IS NULL
            WHERE r.project_id = h.project_id
                AND (r.from_entity_id = h.target_id OR r.to_entity_id = h.target_id)
                AND (r.valid_to IS NULL OR r.valid_to >= now())
            ORDER BY o.id LIMIT 20
        ) ELSE ARRAY[]::uuid[] END
    FROM held h
    WHERE h.position <= greatest(least(p_per_source, 500), 0)
    ORDER BY h.updated_at DESC NULLS LAST, h.target_id, h.rule_id
$fn$;
REVOKE ALL ON FUNCTION public.lodge_access_waiting_records(uuid, integer) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
    GRANT EXECUTE ON FUNCTION public.lodge_access_waiting_records(uuid, integer) TO lodge_app;
END IF; END $grant$;
