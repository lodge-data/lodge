-- These helpers derive only source-owned additions from actual persisted edges.
-- They are trigger/receiver internals, never privileged request entry points.
CREATE FUNCTION lodge_private.marking_project_fence(p_project uuid) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT pg_try_advisory_xact_lock(hashtextextended(p_project::text,1963)) THEN
        RAISE EXCEPTION 'Marking propagation source is busy. Retry the transaction.' USING ERRCODE='55P03';
    END IF;
END
$fn$;

CREATE FUNCTION lodge_private.register_marking_parent(p_source uuid) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    INSERT INTO lodge_private.marking_source_provenance(source_id,marking_id,origin,root_source_id,original_property_name,original_snapshot)
    SELECT a.id,coalesce(m.marking_id,a.key_id),'manual',a.id,nullif(a.property_name,''),to_jsonb(a)
    FROM lodge_private.steward_markings a LEFT JOIN lodge_private.legacy_marking_keys m
      ON m.project_id=a.project_id AND a.key_id IN(m.plain_key,m.sealed_key)
    WHERE a.id=p_source ON CONFLICT DO NOTHING;
END
$fn$;

CREATE FUNCTION lodge_private.derive_marking_source(p_source uuid,p_edge uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE a record; edge public.asset_edges%ROWTYPE; project uuid; target uuid; field text;
    key uuid; identifier uuid;
BEGIN
    PERFORM lodge_private.register_marking_parent(p_source);
    SELECT s.*,p.marking_id,p.origin,p.root_source_id,k.sealed,k.propagates,pr.tenant_id INTO a
    FROM lodge_private.steward_markings s JOIN lodge_private.marking_source_provenance p ON p.source_id=s.id
      JOIN public.access_keys k ON k.id=s.key_id JOIN public.projects pr ON pr.id=s.project_id
    WHERE s.id=p_source AND lodge_private.marking_source_survives(s.id);
    IF NOT FOUND OR NOT a.propagates OR a.target_kind NOT IN ('entity','relationship')
      OR (a.origin IN ('inherited','derived','reconciled') AND NOT lodge_private.robot_marking_source_current(a.id)) THEN RETURN NULL; END IF;
    a.operations:=lodge_private.marking_effective_operations(a.id);
    SELECT * INTO edge FROM public.asset_edges WHERE id=p_edge;
    IF NOT FOUND OR edge.upstream_kind<>a.target_kind OR edge.downstream_kind NOT IN ('entity','relationship')
      OR edge.tenant_id IS DISTINCT FROM a.tenant_id OR coalesce((SELECT logical_asset_id
        FROM lodge_private.asset_access_instances i WHERE i.project_id=a.project_id AND i.asset_kind=a.target_kind
          AND i.asset_id=edge.upstream_id),edge.upstream_id)<>a.target_id THEN RETURN NULL; END IF;
    IF a.property_name='' THEN field:='';
    ELSE
        IF lodge_private.marking_locator_property(edge.locator) IS NOT NULL
           AND lodge_private.marking_locator_property(edge.locator)<>a.property_name THEN RETURN NULL; END IF;
        field:=coalesce(lodge_private.marking_locator_property(edge.downstream_locator),'');
    END IF;
    project:=lodge_private.marking_target_project(edge.downstream_kind,edge.downstream_id,edge.tenant_id);
    -- Refuse cross-project aliases unless this exact legacy marking was mapped
    -- into the destination project by the audited conversion.
    IF project=a.project_id THEN key:=a.key_id;
    ELSE
        SELECT CASE WHEN a.sealed THEN sealed_key ELSE plain_key END INTO key
        FROM lodge_private.legacy_marking_keys WHERE project_id=project AND marking_id=a.marking_id;
        IF key IS NULL THEN RAISE EXCEPTION 'Derived marking has no destination project key' USING ERRCODE='42501'; END IF;
    END IF;
    PERFORM lodge_private.marking_project_fence(a.project_id);
    PERFORM lodge_private.marking_project_fence(project);
    target:=lodge_private.logical_access_target(project,edge.downstream_kind,edge.downstream_id);
    -- Independent paths own independent sources. Only revisiting an ancestor
    -- closes a cycle; a different parent's same-key decision must survive.
    IF EXISTS(WITH RECURSIVE ancestors AS (
        SELECT s.id,s.project_id,s.target_kind,s.target_id,s.property_name,s.key_id,1 AS depth
        FROM lodge_private.steward_markings s WHERE s.id=a.id
        UNION ALL SELECT s.id,s.project_id,s.target_kind,s.target_id,s.property_name,s.key_id,parent.depth+1
        FROM ancestors parent JOIN lodge_private.marking_source_provenance p ON p.source_id=parent.id
        JOIN lodge_private.steward_markings s ON s.id=p.parent_source_id WHERE parent.depth<1000
    ) SELECT 1 FROM ancestors s WHERE s.project_id=project AND s.key_id=key
        AND s.target_kind=edge.downstream_kind AND s.target_id=target AND s.property_name=field) THEN RETURN NULL; END IF;
    SELECT s.id INTO identifier FROM lodge_private.steward_markings s
      JOIN lodge_private.marking_source_provenance p ON p.source_id=s.id
      WHERE p.root_source_id=a.root_source_id AND p.source_edge_id=edge.id AND s.project_id=project AND s.key_id=key
        AND s.target_kind=edge.downstream_kind AND s.target_id=target AND s.property_name=field AND s.removed_at IS NULL;
    IF FOUND THEN
        UPDATE lodge_private.steward_markings SET operations=a.operations
        WHERE id=identifier AND operations IS DISTINCT FROM a.operations;
        IF FOUND THEN PERFORM lodge_private.project_steward_marking(identifier,true); END IF;
        RETURN identifier;
    END IF;
    identifier:=gen_random_uuid();
    INSERT INTO lodge_private.steward_markings(id,project_id,key_id,target_kind,target_id,property_name,operations,assigned_by)
    VALUES(identifier,project,key,edge.downstream_kind,target,field,a.operations,NULL);
    INSERT INTO lodge_private.marking_source_provenance(source_id,marking_id,origin,parent_source_id,root_source_id,
        source_edge_id,original_property_name,original_snapshot)
    VALUES(identifier,a.marking_id,'derived',a.id,a.root_source_id,edge.id,nullif(field,''),
        jsonb_build_object('parent_assignment',to_jsonb(a),'edge',to_jsonb(edge)));
    IF NOT lodge_private.robot_marking_source_current(identifier) THEN
        RAISE EXCEPTION 'Derived marking source evidence changed' USING ERRCODE='42501';
    END IF;
    UPDATE lodge_private.marking_source_provenance SET verified_at=clock_timestamp() WHERE source_id=identifier;
    PERFORM lodge_private.project_steward_marking(identifier,true);
    RETURN identifier;
END
$fn$;

-- A removed source never cascades inline: the exact generation worker withdraws
-- its robot-derived and copied decisions in bounded, durable batches. A
-- worker's own retractions are driven by that worker and stage nothing.
CREATE FUNCTION lodge_private.stage_marking_removal() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF OLD.removed_at IS NULL AND NEW.removed_at IS NOT NULL AND NOT lodge_private.marking_generation_writing() THEN
        PERFORM lodge_private.stage_marking_propagation(NEW.id);
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_stage_marking_removal AFTER UPDATE OF removed_at ON lodge_private.steward_markings
FOR EACH ROW EXECUTE FUNCTION lodge_private.stage_marking_removal();

-- A soft-withdrawn human source remains a decision while any of its independent
-- seals survives. Only the last authenticated publication releases derivations.
CREATE FUNCTION lodge_private.marking_seal_released() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source uuid;
BEGIN
    IF OLD.removed_at IS NULL AND NEW.removed_at IS NOT NULL AND NOT NEW.control_only THEN
        FOR source IN SELECT a.id FROM lodge_private.steward_markings a
            JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
            WHERE a.project_id=NEW.project_id AND a.key_id=NEW.key_id AND a.target_kind=NEW.target_kind
              AND a.target_id=NEW.target_id AND a.property_name=NEW.property_name
              AND (a.removed_at IS NOT NULL OR EXISTS(SELECT 1 FROM lodge_private.marking_source_transfers t
                  WHERE t.copied_source_id=a.id))
              AND NEW.operation=ANY(a.operations) AND p.origin IN ('manual','import','column')
        LOOP
            PERFORM lodge_private.stage_marking_propagation(source);
        END LOOP;
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_marking_seal_released AFTER UPDATE OF removed_at ON lodge_private.sealed_requirements
FOR EACH ROW EXECUTE FUNCTION lodge_private.marking_seal_released();

-- A source change can withdraw decisions beyond the edge's immediate target.
-- Follow each source once, including transferred decisions. A surviving human
-- seal stops withdrawal below that independent decision.
CREATE FUNCTION lodge_private.marking_withdrawal_sources(p_sources uuid[]) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT lodge_private.marking_withdrawal_sources(p_sources,NULL::text[],NULL::uuid)
$fn$;

CREATE FUNCTION lodge_private.marking_edge_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE actor lodge_private.marking_lineage_actors%ROWTYPE;
    affected uuid[]; roots uuid[]; pending_edges uuid[]; pending_roots uuid[]; changed_edges text; root uuid; worker_current boolean;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM lodge_private.steward_markings WHERE removed_at IS NULL)
       AND NOT EXISTS(SELECT 1 FROM lodge_private.sealed_requirements WHERE removed_at IS NULL) THEN RETURN NULL; END IF;
    IF TG_OP<>'INSERT' THEN
        changed_edges:=CASE WHEN TG_OP='DELETE' THEN 'SELECT id FROM lodge_old_marking_edges' ELSE
            'SELECT o.id FROM lodge_old_marking_edges o JOIN lodge_new_marking_edges n USING(id)
             WHERE ROW(o.tenant_id,o.upstream_kind,o.upstream_id,o.downstream_kind,o.downstream_id,o.locator,o.downstream_locator)
               IS DISTINCT FROM ROW(n.tenant_id,n.upstream_kind,n.upstream_id,n.downstream_kind,n.downstream_id,n.locator,n.downstream_locator)' END;
        EXECUTE 'SELECT array_agg(a.id) FROM ('||changed_edges||') changed
            JOIN lodge_private.marking_source_provenance p ON p.source_edge_id=changed.id
            JOIN lodge_private.steward_markings a ON a.id=p.source_id AND a.removed_at IS NULL
            WHERE p.origin IN (''inherited'',''derived'',''reconciled'')' INTO affected;
        -- An edge inside a still-unpublished generation has no derived source yet.
        -- Removing it still withdraws a decision that is already committed and
        -- held, so it needs the same verified removal authority.
        EXECUTE 'SELECT coalesce(array_agg(DISTINCT e.id),''{}''::uuid[]),coalesce(array_agg(DISTINCT g.root_source_id),''{}''::uuid[])
            FROM ('||changed_edges||') changed JOIN lodge_old_marking_edges e ON e.id=changed.id
            JOIN lodge_private.access_generation_targets t ON t.target_kind=e.downstream_kind
              AND t.target_id=coalesce((SELECT i.logical_asset_id FROM lodge_private.asset_access_instances i
                WHERE i.project_id=t.project_id AND i.asset_kind=e.downstream_kind AND i.asset_id=e.downstream_id),e.downstream_id)
            JOIN lodge_private.access_source_generations g ON g.id=t.generation_id AND g.adapter=''marking''
              AND g.published_at IS NULL
            JOIN lodge_private.access_source_heads h ON h.adapter=g.adapter AND h.root_source_id=g.root_source_id
              AND h.current_generation=g.id' INTO pending_edges,pending_roots;
        IF cardinality(affected)>0 OR cardinality(pending_edges)>0 THEN
            SELECT array_agg(DISTINCT p.root_source_id) INTO roots FROM lodge_private.marking_source_provenance p
                WHERE p.source_id=ANY(coalesce(affected,'{}'::uuid[])) AND p.root_source_id IS NOT NULL;
            roots:=ARRAY(SELECT DISTINCT unnest(coalesce(roots,'{}'::uuid[])||pending_roots));
            SELECT * INTO actor FROM lodge_private.marking_lineage_actors
            WHERE backend_pid=pg_backend_pid() AND transaction_id=pg_current_xact_id();
            IF NOT FOUND OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
               OR actor.actor_id::text IS DISTINCT FROM current_setting('lodge.principal_id',true) THEN
                RAISE EXCEPTION 'Verified initiator and current marking removal authority are required' USING ERRCODE='42501';
            END IF;
            EXECUTE 'SELECT NOT EXISTS(SELECT 1 FROM lodge_old_marking_edges e
                WHERE (e.id=ANY($3) OR EXISTS(SELECT 1 FROM lodge_private.marking_source_provenance p
                  WHERE p.source_edge_id=e.id AND p.source_id=ANY($2)))
                AND NOT lodge_private.marking_lineage_worker_current($1,to_jsonb(e)))'
                INTO worker_current USING actor,coalesce(affected,'{}'::uuid[]),pending_edges;
            IF NOT worker_current THEN
                RAISE EXCEPTION 'The initiating run was cancelled, lost its lease or changed its reviewed source' USING ERRCODE='42501';
            END IF;
            PERFORM lodge_private.require_marking_withdrawal(
                coalesce(affected,'{}'::uuid[])||pending_roots,actor.actor_id,actor.tenant_id);
        END IF;
        -- The worker withdraws every derived source whose edge no longer
        -- supports it and replays each original root, so converging paths can
        -- replace a withdrawn primary parent without enumerating paths here.
        FOREACH root IN ARRAY coalesce(roots,'{}'::uuid[]) LOOP
            PERFORM lodge_private.stage_marking_propagation(root);
        END LOOP;
    END IF;
    IF TG_OP<>'DELETE' THEN
        FOR root IN SELECT DISTINCT coalesce(provenance.root_source_id,a.id) FROM lodge_new_marking_edges e
            JOIN public.projects p ON p.tenant_id IS NOT DISTINCT FROM e.tenant_id
            JOIN lodge_private.steward_markings a ON a.project_id=p.id AND a.target_kind=e.upstream_kind
              AND (a.target_id=e.upstream_id OR EXISTS(SELECT 1 FROM lodge_private.asset_access_instances i
                WHERE i.project_id=a.project_id AND i.asset_kind=a.target_kind AND i.asset_id=e.upstream_id AND i.logical_asset_id=a.target_id))
            LEFT JOIN lodge_private.marking_source_provenance provenance ON provenance.source_id=a.id
            WHERE lodge_private.marking_source_survives(a.id)
            ORDER BY 1
        LOOP PERFORM lodge_private.stage_marking_propagation(root); END LOOP;
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_marking_edge_insert AFTER INSERT ON public.asset_edges
REFERENCING NEW TABLE AS lodge_new_marking_edges FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.marking_edge_changed();
CREATE TRIGGER lodge_marking_edge_update AFTER UPDATE ON public.asset_edges
REFERENCING OLD TABLE AS lodge_old_marking_edges NEW TABLE AS lodge_new_marking_edges
FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.marking_edge_changed();
CREATE TRIGGER lodge_marking_edge_delete AFTER DELETE ON public.asset_edges
REFERENCING OLD TABLE AS lodge_old_marking_edges FOR EACH STATEMENT EXECUTE FUNCTION lodge_private.marking_edge_changed();

DO $assignment_hook$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.assign_steward_marking(uuid,uuid,uuid,jsonb)'::regprocedure);
    changed:=replace(definition,'PERFORM lodge_private.project_steward_marking(identifier,true);',
        'PERFORM lodge_private.project_steward_marking(identifier,true);
         PERFORM lodge_private.stage_marking_propagation(identifier);');
    IF changed=definition THEN RAISE EXCEPTION 'Marking propagation receiver inventory changed'; END IF;
    EXECUTE changed;
    definition:=pg_get_functiondef('lodge_private.remove_steward_marking(uuid,uuid,uuid,jsonb)'::regprocedure);
    changed:=replace(definition,'RETURN jsonb_build_object(''removed'',true,''sealed_floor_ids'',floors);',
        'PERFORM lodge_private.stage_marking_propagation(a.id);
         RETURN jsonb_build_object(''removed'',true,''sealed_floor_ids'',floors);');
    IF changed=definition THEN RAISE EXCEPTION 'Marking source removal receiver inventory changed'; END IF;
    EXECUTE changed;
    definition:=pg_get_functiondef('lodge_private.publish_sealed_removal(uuid,integer)'::regprocedure);
    changed:=replace(definition,'PERFORM lodge_private.project_steward_marking(saved.assignment_id,false);',
        'PERFORM lodge_private.project_steward_marking(saved.assignment_id,false);
         PERFORM lodge_private.stage_marking_propagation(saved.assignment_id);');
    IF changed=definition THEN RAISE EXCEPTION 'Marking control publication inventory changed'; END IF;
    EXECUTE changed;
END
$assignment_hook$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;

