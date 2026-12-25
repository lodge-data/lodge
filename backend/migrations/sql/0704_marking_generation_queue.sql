-- Marking adapter for the shared source-generation queue. A source change only
-- records its root here. At commit, the affected targets (decided by the
-- set-based walk) are held; the governance worker then derives and withdraws
-- sources in bounded batches and publishes, which releases the holds.
CREATE FUNCTION lodge_private.marking_generation_writing() RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM lodge_private.access_generation_writers w
        JOIN lodge_private.access_source_generations g ON g.id=w.generation_id AND g.adapter='marking'
        WHERE w.backend_pid=pg_backend_pid() AND w.transaction_id=pg_current_xact_id())
$fn$;

CREATE FUNCTION lodge_private.stage_marking_propagation(p_source uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE root uuid; project uuid; tenant uuid; marking uuid; actor uuid; deleted boolean;
BEGIN
    SELECT project_id INTO STRICT project FROM lodge_private.steward_markings WHERE id=p_source;
    PERFORM lodge_private.register_marking_parent(p_source);
    SELECT coalesce(p.root_source_id,p_source),p.marking_id INTO root,marking
    FROM lodge_private.marking_source_provenance p WHERE p.source_id=p_source;
    SELECT NOT EXISTS(SELECT 1 FROM lodge_private.steward_markings WHERE id=root) INTO deleted;
    IF NOT deleted THEN
        SELECT coalesce(p.marking_id,marking) INTO marking
        FROM lodge_private.marking_source_provenance p WHERE p.source_id=root;
    END IF;
    SELECT p.tenant_id INTO tenant FROM public.projects p WHERE p.id=project;
    SELECT u.id INTO actor FROM public.users u WHERE u.id::text=current_setting('lodge.principal_id',true)
        AND current_setting('lodge.principal_kind',true)='user';
    RETURN lodge_private.stage_access_generation('marking',root,tenant,project,
        jsonb_build_object('source_deleted',deleted,'provenance',jsonb_build_object('marking_id',marking)),
        jsonb_build_object('adapter','marking','root_source_id',root),actor,
        NOT lodge_private.marking_source_survives(root));
END
$fn$;

CREATE FUNCTION lodge_private.prepare_marking_generation(p_generation uuid) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.access_source_generations%ROWTYPE;
BEGIN
    SELECT * INTO STRICT saved FROM lodge_private.access_source_generations WHERE id=p_generation AND adapter='marking';
    -- Targets the worker can add or widen come from the set-based walk. Targets
    -- it can withdraw are the live decisions this root already owns. The root
    -- decision itself is already projected by the request transaction.
    INSERT INTO lodge_private.access_generation_targets(generation_id,project_id,target_kind,target_id,operations)
    SELECT saved.id,t.project_id,t.target_kind,t.target_id,array_agg(DISTINCT t.operation ORDER BY t.operation)
    FROM (
        SELECT w.project_id,w.target_kind,w.target_id,w.operation
        FROM lodge_private.marking_generation_walk(saved.root_source_id) w
        WHERE w.operation IS NOT NULL AND (w.edge_id IS NOT NULL OR w.copied_source_id IS NOT NULL)
        UNION ALL
        SELECT s.project_id,s.target_kind,s.target_id,operation
        FROM lodge_private.marking_source_provenance p
        JOIN lodge_private.steward_markings s ON s.id=p.source_id AND s.removed_at IS NULL
        CROSS JOIN LATERAL unnest(s.operations) operation
        WHERE p.root_source_id=saved.root_source_id AND s.id<>saved.root_source_id
    ) t GROUP BY t.project_id,t.target_kind,t.target_id
    ON CONFLICT(generation_id,project_id,target_kind,target_id) DO NOTHING;
    PERFORM lodge_private.seal_access_generation_preparation(p_generation,
        lodge_private.hold_access_generation_rows(p_generation));
END
$fn$;

CREATE FUNCTION lodge_private.prepare_marking_generation_at_commit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE pending uuid;
BEGIN
    SELECT g.id INTO pending FROM lodge_private.access_source_heads h
    JOIN lodge_private.access_source_generations g ON g.id=h.current_generation
    WHERE h.adapter='marking' AND h.root_source_id=NEW.root_source_id
      AND g.prepared_at IS NULL AND g.created_transaction=pg_current_xact_id();
    IF FOUND THEN PERFORM lodge_private.prepare_marking_generation(pending); END IF;
    RETURN NULL;
END
$fn$;
-- Same-event deferred triggers fire by name, so this one precedes the guard.
CREATE CONSTRAINT TRIGGER access_generation_prepare_marking AFTER INSERT OR UPDATE ON lodge_private.access_source_heads
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.adapter='marking')
EXECUTE FUNCTION lodge_private.prepare_marking_generation_at_commit();

-- One bounded durable step. Phases run withdraw, expand, publish: unsupported
-- derived sources are withdrawn first, so the expansion that follows can let a
-- converging path replace a withdrawn primary parent. Every step first proves the exact generation is
-- still the newest, its work is running under this attempt and the lease is live.
CREATE FUNCTION lodge_private.run_marking_generation_step(p_generation uuid,p_work uuid,p_attempt integer,
    p_limit integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.access_source_generations%ROWTYPE;
    state lodge_private.marking_generation_progress%ROWTYPE;
    source uuid; edge uuid; child uuid; done integer:=0; exhausted boolean; item record; removed integer:=0; ids uuid[]; candidate record;
    copy_parent uuid;
BEGIN
    IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 5000 THEN
        RAISE EXCEPTION 'Invalid generation batch size' USING ERRCODE='22023';
    END IF;
    IF NOT lodge_private.access_generation_current(p_generation,p_work,p_attempt) THEN
        RETURN jsonb_build_object('state','stale');
    END IF;
    PERFORM lodge_private.register_access_generation_writer(p_generation,p_work,p_attempt);
    SELECT * INTO STRICT saved FROM lodge_private.access_source_generations WHERE id=p_generation AND adapter='marking';
    INSERT INTO lodge_private.marking_generation_progress(generation_id) VALUES(p_generation) ON CONFLICT DO NOTHING;
    SELECT * INTO STRICT state FROM lodge_private.marking_generation_progress WHERE generation_id=p_generation FOR UPDATE;
    IF NOT state.seeded THEN
        INSERT INTO lodge_private.marking_generation_frontier(generation_id,source_id)
        SELECT p_generation,saved.root_source_id WHERE lodge_private.marking_source_survives(saved.root_source_id)
        ON CONFLICT DO NOTHING;
        UPDATE lodge_private.marking_generation_progress SET seeded=true WHERE generation_id=p_generation;
    END IF;

    IF state.phase='expand' THEN
        -- The budget counts sources and derived edges, so one source with a very
        -- large fan-out resumes from its edge cursor in the next batch.
        FOR item IN SELECT f.source_id,f.started,f.edge_cursor,f.copy_cursor,f.copies_expanded FROM lodge_private.marking_generation_frontier f
            WHERE f.generation_id=p_generation AND NOT f.expanded ORDER BY f.seq FOR UPDATE
        LOOP
            EXIT WHEN done>=p_limit;
            source:=item.source_id;
            done:=done+1;
            IF NOT item.started THEN
                UPDATE lodge_private.marking_generation_frontier SET started=true
                WHERE generation_id=p_generation AND source_id=source;
                INSERT INTO lodge_private.marking_generation_visited(generation_id,root_source_id,project_id,
                    target_kind,target_id,property_name,key_id)
                SELECT p_generation,p.root_source_id,s.project_id,s.target_kind,s.target_id,s.property_name,s.key_id
                FROM lodge_private.steward_markings s JOIN lodge_private.marking_source_provenance p ON p.source_id=s.id
                WHERE s.id=source AND lodge_private.marking_source_survives(s.id) ON CONFLICT DO NOTHING;
                IF NOT FOUND THEN
                    UPDATE lodge_private.marking_generation_frontier SET expanded=true
                    WHERE generation_id=p_generation AND source_id=source;
                    CONTINUE;
                END IF;
            END IF;
            -- Copies share the same budget as edges. A durable cursor keeps a
            -- source with many transferred decisions from exhausting one batch.
            IF NOT item.copies_expanded THEN
                exhausted:=true;
                FOR child IN SELECT t.copied_source_id FROM lodge_private.marking_source_transfers t
                    JOIN lodge_private.steward_markings a ON a.id=t.copied_source_id
                    WHERE t.source_id=source AND a.removed_at IS NULL
                      AND (item.copy_cursor IS NULL OR t.copied_source_id>item.copy_cursor)
                    ORDER BY t.copied_source_id
                LOOP
                    IF done>=p_limit THEN exhausted:=false; EXIT; END IF;
                    done:=done+1;
                    UPDATE lodge_private.marking_generation_frontier SET copy_cursor=child
                    WHERE generation_id=p_generation AND source_id=source;
                    PERFORM lodge_private.project_steward_marking(child,true);
                    INSERT INTO lodge_private.marking_generation_frontier(generation_id,source_id)
                    SELECT p_generation,child WHERE lodge_private.marking_source_survives(child)
                    ON CONFLICT DO NOTHING;
                END LOOP;
                IF NOT exhausted THEN CONTINUE; END IF;
                UPDATE lodge_private.marking_generation_frontier SET copies_expanded=true
                WHERE generation_id=p_generation AND source_id=source;
            END IF;
            exhausted:=true;
            FOR edge IN SELECT e.id FROM lodge_private.steward_markings s JOIN public.projects p ON p.id=s.project_id
                JOIN public.asset_edges e ON e.upstream_kind=s.target_kind AND e.tenant_id IS NOT DISTINCT FROM p.tenant_id
                  AND (e.upstream_id=s.target_id OR EXISTS(SELECT 1 FROM lodge_private.asset_access_instances i
                    WHERE i.project_id=s.project_id AND i.asset_kind=s.target_kind AND i.asset_id=e.upstream_id
                      AND i.logical_asset_id=s.target_id))
                WHERE s.id=source AND lodge_private.marking_source_survives(s.id)
                  AND (item.edge_cursor IS NULL OR e.id>item.edge_cursor) ORDER BY e.id
            LOOP
                IF done>=p_limit THEN exhausted:=false; EXIT; END IF;
                done:=done+1;
                UPDATE lodge_private.marking_generation_frontier SET edge_cursor=edge
                WHERE generation_id=p_generation AND source_id=source;
                child:=lodge_private.derive_marking_source(source,edge);
                IF child IS NULL THEN CONTINUE; END IF;
                IF EXISTS(SELECT 1 FROM lodge_private.steward_markings s WHERE s.id=child
                    AND cardinality(s.operations)>0 AND NOT EXISTS(
                        SELECT 1 FROM lodge_private.access_generation_targets t
                        WHERE t.generation_id=p_generation AND t.project_id=s.project_id
                          AND t.target_kind=s.target_kind AND t.target_id=s.target_id AND s.operations<@t.operations)) THEN
                    RAISE EXCEPTION 'A derived marking target was not protected by its generation' USING ERRCODE='42501';
                END IF;
                INSERT INTO lodge_private.marking_generation_frontier(generation_id,source_id)
                VALUES(p_generation,child) ON CONFLICT DO NOTHING;
            END LOOP;
            IF exhausted THEN
                UPDATE lodge_private.marking_generation_frontier SET expanded=true
                WHERE generation_id=p_generation AND source_id=source;
            END IF;
        END LOOP;
        IF done=0 THEN
            UPDATE lodge_private.marking_generation_progress SET phase='publish' WHERE generation_id=p_generation;
        END IF;
        UPDATE lodge_private.marking_generation_progress SET handled=handled+done WHERE generation_id=p_generation;
        RETURN jsonb_build_object('state','running','phase',CASE WHEN done=0 THEN 'publish' ELSE 'expand' END,
            'handled',done,'processed',state.handled+done);
    END IF;

    IF state.phase='withdraw' THEN
        SELECT array_agg(chosen.source_id ORDER BY chosen.source_id) INTO ids FROM (
            SELECT p.source_id FROM lodge_private.marking_source_provenance p
            JOIN lodge_private.steward_markings s ON s.id=p.source_id AND s.removed_at IS NULL
            WHERE p.root_source_id=saved.root_source_id AND p.source_id<>saved.root_source_id
              AND (state.withdraw_cursor IS NULL OR p.source_id>state.withdraw_cursor)
            ORDER BY p.source_id LIMIT p_limit) chosen;
        IF ids IS NULL THEN
            UPDATE lodge_private.marking_generation_progress SET withdraw_cursor=NULL,withdraw_removed=0,
                phase=CASE WHEN state.withdraw_removed>0 THEN 'withdraw' ELSE 'expand' END
            WHERE generation_id=p_generation;
            RETURN jsonb_build_object('state','running','phase',CASE WHEN state.withdraw_removed>0
                THEN 'withdraw' ELSE 'expand' END,'handled',0,'processed',state.handled);
        END IF;
        FOR candidate IN SELECT s.id,s.project_id,p.origin,p.verified_at FROM unnest(ids) listed(id)
            JOIN lodge_private.steward_markings s ON s.id=listed.id
            JOIN lodge_private.marking_source_provenance p ON p.source_id=s.id ORDER BY s.id
        LOOP
            done:=done+1;
            copy_parent:=(SELECT t.source_id FROM lodge_private.marking_source_transfers t
                WHERE t.copied_source_id=candidate.id);
            IF copy_parent IS NOT NULL THEN
                IF NOT lodge_private.marking_source_survives(copy_parent) AND NOT EXISTS(
                    SELECT 1 FROM lodge_private.sealed_requirements f
                    WHERE f.assignment_id=candidate.id AND f.control_only AND f.removed_at IS NULL) THEN
                    PERFORM lodge_private.marking_project_fence(candidate.project_id);
                    PERFORM lodge_private.project_steward_marking(candidate.id,false);
                    UPDATE lodge_private.steward_markings SET removed_at=clock_timestamp() WHERE id=candidate.id;
                    removed:=removed+1;
                END IF;
            ELSIF candidate.origin IN ('inherited','derived','reconciled') AND candidate.verified_at IS NOT NULL
                AND NOT lodge_private.robot_marking_source_current(candidate.id) THEN
                IF lodge_private.retract_marking_source(candidate.id) THEN removed:=removed+1; END IF;
            END IF;
        END LOOP;
        UPDATE lodge_private.marking_generation_progress SET withdraw_cursor=ids[cardinality(ids)],
            withdraw_removed=withdraw_removed+removed,handled=handled+done WHERE generation_id=p_generation;
        RETURN jsonb_build_object('state','running','phase','withdraw','handled',done,'removed',removed,'processed',state.handled+done);
    END IF;

    PERFORM lodge_private.complete_access_generation(p_generation,p_work,p_attempt);
    DELETE FROM lodge_private.marking_generation_frontier f USING lodge_private.access_source_generations g
    WHERE f.generation_id=g.id AND g.adapter='marking' AND g.root_source_id=saved.root_source_id
        AND g.source_epoch<=saved.source_epoch;
    DELETE FROM lodge_private.marking_generation_visited v USING lodge_private.access_source_generations g
    WHERE v.generation_id=g.id AND g.adapter='marking' AND g.root_source_id=saved.root_source_id
        AND g.source_epoch<=saved.source_epoch;
    DELETE FROM lodge_private.marking_generation_progress q USING lodge_private.access_source_generations g
    WHERE q.generation_id=g.id AND g.adapter='marking' AND g.root_source_id=saved.root_source_id
        AND g.source_epoch<=saved.source_epoch AND g.id<>saved.id;
    RETURN jsonb_build_object('state','published','handled',state.handled);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_generation_writing(),lodge_private.stage_marking_propagation(uuid),
    lodge_private.prepare_marking_generation(uuid),lodge_private.prepare_marking_generation_at_commit(),
    lodge_private.run_marking_generation_step(uuid,uuid,integer,integer),
    lodge_private.stage_marking_removal() FROM PUBLIC;
