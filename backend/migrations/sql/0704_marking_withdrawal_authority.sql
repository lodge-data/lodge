-- Withdrawal support is operation-specific. An agent seal cannot retain an
-- export decision, and one independent surviving floor owns only its operation.
CREATE FUNCTION lodge_private.marking_withdrawal_sources(p_sources uuid[],
    p_operations text[],p_excluded_floor uuid) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH RECURSIVE withdrawn(id,operation) AS (
        SELECT a.id,operation FROM lodge_private.steward_markings a
        CROSS JOIN LATERAL unnest(CASE
            WHEN cardinality(lodge_private.marking_effective_operations(a.id))=0 THEN ARRAY[NULL]::text[]
            ELSE lodge_private.marking_effective_operations(a.id) END) operation
        WHERE a.id=ANY(p_sources) AND (p_operations IS NULL OR operation=ANY(p_operations))
        UNION
        SELECT child.id,previous.operation FROM withdrawn previous
        JOIN lodge_private.steward_markings parent ON parent.id=previous.id
        JOIN lodge_private.marking_source_provenance pp ON pp.source_id=parent.id
        JOIN lodge_private.marking_source_provenance cp ON cp.parent_source_id=parent.id
        JOIN lodge_private.steward_markings child ON child.id=cp.source_id
        WHERE ((previous.operation IS NULL AND lodge_private.marking_source_survives(child.id)
            AND NOT EXISTS(SELECT 1 FROM lodge_private.sealed_requirements f
                WHERE f.assignment_id=child.id AND f.control_only AND f.removed_at IS NULL))
            OR previous.operation=ANY(lodge_private.marking_effective_operations(child.id)))
          AND (cp.origin IN ('inherited','derived','reconciled') OR EXISTS(
            SELECT 1 FROM lodge_private.marking_source_transfers t
            WHERE t.source_id=parent.id AND t.copied_source_id=child.id))
          AND NOT (pp.origin IN ('manual','import','column') AND EXISTS(
            SELECT 1 FROM lodge_private.sealed_requirements floor
            WHERE floor.project_id=parent.project_id AND floor.target_kind=parent.target_kind
              AND floor.target_id=parent.target_id AND floor.property_name=parent.property_name
              AND floor.key_id=parent.key_id AND floor.operation=previous.operation
              AND floor.id IS DISTINCT FROM p_excluded_floor
              AND NOT floor.control_only AND floor.removed_at IS NULL))
    ) SELECT DISTINCT id FROM withdrawn
$fn$;

CREATE FUNCTION lodge_private.require_marking_withdrawal(p_sources uuid[],p_actor uuid,p_tenant uuid,
    p_operations text[] DEFAULT NULL,p_excluded_floor uuid DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE needed record;
BEGIN
    FOR needed IN SELECT DISTINCT a.project_id,a.key_id,p.tenant_id FROM lodge_private.steward_markings a
        JOIN public.projects p ON p.id=a.project_id
        WHERE a.id IN (SELECT lodge_private.marking_withdrawal_sources(p_sources,p_operations,p_excluded_floor))
        ORDER BY a.project_id,a.key_id
    LOOP
        PERFORM lodge_private.marking_project_fence(needed.project_id);
        IF p_tenant IS DISTINCT FROM needed.tenant_id
           OR NOT lodge_private.key_action_authorized(needed.project_id,needed.key_id,p_actor,'remove') THEN
            RAISE EXCEPTION 'Current marking removal authority is required for this source change' USING ERRCODE='42501';
        END IF;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_withdrawal_sources(uuid[],text[],uuid),
    lodge_private.require_marking_withdrawal(uuid[],uuid,uuid,text[],uuid) FROM PUBLIC;

-- Both mutation boundaries already establish the real authenticated person:
-- the signed marking receiver or an exact persisted dual-approval work item.
DO $withdrawal_guards$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.remove_steward_marking(uuid,uuid,uuid,jsonb)'::regprocedure);
    changed:=replace(definition,'UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp(),removed_by=p_actor WHERE id=a.id;',
        'PERFORM lodge_private.require_marking_withdrawal(ARRAY[a.id],p_actor,
             (SELECT tenant_id FROM public.projects WHERE id=p_project));
         UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp(),removed_by=p_actor WHERE id=a.id;');
    IF changed=definition THEN RAISE EXCEPTION 'Marking source withdrawal inventory changed'; END IF;
    EXECUTE changed;
    definition:=pg_get_functiondef('lodge_private.publish_sealed_removal(uuid,integer)'::regprocedure);
    changed:=replace(definition,'UPDATE lodge_private.sealed_requirements SET removed_at=clock_timestamp() WHERE id=floor;',
        'IF saved.control_only THEN
             PERFORM lodge_private.require_marking_withdrawal(ARRAY[saved.assignment_id],job.requested_by,job.tenant_id);
         ELSE
             PERFORM lodge_private.require_marking_withdrawal(ARRAY(
                 SELECT a.id FROM lodge_private.steward_markings a
                 JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
                 WHERE a.project_id=saved.project_id AND a.key_id=saved.key_id
                   AND a.target_kind=saved.target_kind AND a.target_id=saved.target_id
                   AND a.property_name=saved.property_name AND p.origin IN (''manual'',''import'',''column'')
                   AND saved.operation=ANY(lodge_private.marking_effective_operations(a.id))
                   AND NOT saved.operation=ANY(lodge_private.marking_effective_operations(a.id,saved.id))),
                 job.requested_by,job.tenant_id,ARRAY[saved.operation],saved.id);
         END IF;
         UPDATE lodge_private.sealed_requirements SET removed_at=clock_timestamp() WHERE id=floor;');
    IF changed=definition THEN RAISE EXCEPTION 'Sealed source publication inventory changed'; END IF;
    EXECUTE changed;
END
$withdrawal_guards$;
