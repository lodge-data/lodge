-- Original decisions remain immutable evidence. Effective support can narrow
-- after authenticated seal publication or an upstream-source withdrawal.
CREATE FUNCTION lodge_private.marking_effective_operations(p_source uuid,p_excluded_floor uuid) RETURNS text[]
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH RECURSIVE support(id) AS (
        SELECT id FROM lodge_private.steward_markings WHERE id=p_source
        UNION
        SELECT parent.id FROM support previous
        JOIN lodge_private.steward_markings child ON child.id=previous.id
        JOIN lodge_private.marking_source_provenance p ON p.source_id=child.id
        JOIN lodge_private.steward_markings parent ON parent.id=p.parent_source_id
        WHERE child.removed_at IS NULL
          AND (p.origin IN ('inherited','derived','reconciled') OR EXISTS(
            SELECT 1 FROM lodge_private.marking_source_transfers t
            WHERE t.copied_source_id=child.id AND t.source_id=parent.id))
    ), operations AS (
        SELECT unnest(a.operations) AS operation FROM support s
        JOIN lodge_private.steward_markings a ON a.id=s.id
        LEFT JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
        WHERE coalesce(p.origin,'manual') IN ('manual','import','column') AND a.removed_at IS NULL
          AND NOT EXISTS(SELECT 1 FROM lodge_private.marking_source_transfers t WHERE t.copied_source_id=a.id)
        UNION
        SELECT floor.operation FROM support s JOIN lodge_private.steward_markings a ON a.id=s.id
        JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
        JOIN lodge_private.sealed_requirements floor ON floor.project_id=a.project_id AND floor.key_id=a.key_id
          AND floor.target_kind=a.target_kind AND floor.target_id=a.target_id AND floor.property_name=a.property_name
          AND floor.operation=ANY(a.operations) AND NOT floor.control_only AND floor.removed_at IS NULL
          AND floor.id IS DISTINCT FROM p_excluded_floor
        WHERE p.origin IN ('manual','import','column')
    ) SELECT coalesce(array_agg(operation ORDER BY operation),'{}'::text[]) FROM operations
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_effective_operations(uuid,uuid) FROM PUBLIC;
CREATE FUNCTION lodge_private.marking_effective_operations(p_source uuid) RETURNS text[]
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT lodge_private.marking_effective_operations(p_source,NULL::uuid)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_effective_operations(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.project_steward_marking(p_id uuid,p_active boolean)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE a lodge_private.steward_markings%ROWTYPE; requirement uuid; effective text[]:='{}'::text[];
BEGIN
    SELECT * INTO STRICT a FROM lodge_private.steward_markings WHERE id=p_id;
    IF p_active THEN
        IF NOT EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p WHERE p.source_id=a.id
            AND p.origin IN ('inherited','derived','reconciled'))
            OR lodge_private.robot_marking_source_current(a.id,false) THEN
            effective:=lodge_private.marking_effective_operations(a.id);
        END IF;
        requirement:=public.lodge_intern_access_tuple(a.project_id,'[]'::jsonb,ARRAY[a.key_id]);
    END IF;
    IF a.property_name='' THEN
        PERFORM public.lodge_set_access_contributions(a.project_id,'direct',a.id,jsonb_build_array(
            jsonb_build_object('target_kind',a.target_kind,'target_id',a.target_id,
                'tuple_id',CASE WHEN 'read'=ANY(effective) THEN requirement END)));
    ELSE
        PERFORM lodge_private.set_access_field_contribution(a.project_id,'direct',a.id,
            a.target_kind,a.target_id,a.property_name,CASE WHEN 'read'=ANY(effective) THEN requirement END);
    END IF;
    DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=a.project_id
        AND target_kind=a.target_kind AND target_id=a.target_id AND source_kind='steward' AND source_id=a.id
        AND NOT operation=ANY(effective);
    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
        operation,property_name,source_kind,source_id,tuple_id)
    SELECT a.project_id,a.target_kind,a.target_id,operation,a.property_name,'steward',a.id,requirement
    FROM unnest(effective) operation WHERE operation<>'read'
    ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
    DO UPDATE SET tuple_id=EXCLUDED.tuple_id;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.project_steward_marking(uuid,boolean) FROM PUBLIC;
