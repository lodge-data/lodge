-- Adapter-only queue mechanics. These functions grant no authority to interpret
-- payloads or write access requirements; each adapter proves its own source.
CREATE FUNCTION lodge_private.stage_access_generation(p_adapter text,p_root uuid,p_tenant uuid,
    p_project uuid,p_snapshot jsonb,p_evidence jsonb,p_actor uuid,p_removal boolean) RETURNS uuid
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE head lodge_private.access_source_heads%ROWTYPE;
    previous lodge_private.access_source_generations%ROWTYPE;
    identifier uuid:=gen_random_uuid(); work_id uuid:=gen_random_uuid();
BEGIN
    IF p_adapter IS NULL OR p_adapter NOT IN ('marking','subject') OR p_root IS NULL
        OR jsonb_typeof(p_snapshot) IS DISTINCT FROM 'object'
        OR jsonb_typeof(p_evidence) IS DISTINCT FROM 'object' OR p_removal IS NULL THEN
        RAISE EXCEPTION 'A complete adapter source decision is required' USING ERRCODE='22023';
    END IF;
    IF p_project IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.projects p WHERE p.id=p_project
        AND p.tenant_id IS NOT DISTINCT FROM p_tenant) THEN
        RAISE EXCEPTION 'The generation project changed' USING ERRCODE='42501';
    END IF;
    INSERT INTO lodge_private.access_source_heads(adapter,root_source_id,source_snapshot)
    VALUES(p_adapter,p_root,p_snapshot) ON CONFLICT DO NOTHING;
    SELECT * INTO STRICT head FROM lodge_private.access_source_heads
    WHERE adapter=p_adapter AND root_source_id=p_root FOR UPDATE NOWAIT;
    SELECT * INTO previous FROM lodge_private.access_source_generations WHERE id=head.current_generation;
    IF FOUND AND previous.created_transaction=pg_current_xact_id()
        AND previous.created_statement=statement_timestamp() AND previous.source_snapshot=p_snapshot
        AND previous.initiating_evidence=p_evidence AND previous.requested_by IS NOT DISTINCT FROM p_actor
        AND previous.requires_removal=p_removal THEN RETURN previous.id; END IF;
    IF previous.published_at IS NULL THEN
        UPDATE public.access_work SET status=CASE WHEN status='running' THEN 'cancelling' ELSE 'cancelled' END,
            finished_at=CASE WHEN status='queued' THEN clock_timestamp() ELSE finished_at END
        WHERE id=previous.work_id AND status IN ('queued','running');
    END IF;
    INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
    VALUES(work_id,p_tenant,p_project,'source_propagate',jsonb_build_object('adapter',p_adapter,
        'generation_id',identifier),p_actor);
    INSERT INTO lodge_private.access_source_generations(id,adapter,root_source_id,source_epoch,work_id,
        source_snapshot,initiating_evidence,requested_by,requires_removal)
    VALUES(identifier,p_adapter,p_root,head.source_epoch+1,work_id,p_snapshot,p_evidence,p_actor,p_removal);
    UPDATE lodge_private.access_source_heads SET source_epoch=head.source_epoch+1,
        source_snapshot=p_snapshot,current_generation=identifier
    WHERE adapter=p_adapter AND root_source_id=p_root;
    RETURN identifier;
END
$fn$;

-- The merge and hold step is shared: an adapter either passes its complete
-- target array or inserts its own target rows first, then holds every one.
CREATE FUNCTION lodge_private.hold_access_generation_rows(p_generation uuid) RETURNS bigint
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.access_source_generations%ROWTYPE; total bigint;
BEGIN
    SELECT g.* INTO STRICT saved FROM lodge_private.access_source_generations g
    JOIN lodge_private.access_source_heads h ON h.adapter=g.adapter AND h.root_source_id=g.root_source_id
        AND h.current_generation=g.id AND h.source_epoch=g.source_epoch WHERE g.id=p_generation;
    IF saved.prepared_at IS NOT NULL OR saved.created_transaction<>pg_current_xact_id() THEN
        RAISE EXCEPTION 'Generation preparation is immutable' USING ERRCODE='42501';
    END IF;
    -- A superseded generation's holds stay until the newest one publishes.
    INSERT INTO lodge_private.access_generation_targets(generation_id,project_id,target_kind,target_id,operations)
    SELECT saved.id,t.project_id,t.target_kind,t.target_id,array_agg(DISTINCT operation ORDER BY operation)
    FROM lodge_private.access_generation_targets t
    JOIN lodge_private.access_source_generations g ON g.id=t.generation_id
    CROSS JOIN LATERAL unnest(t.operations) operation
    WHERE g.adapter=saved.adapter AND g.root_source_id=saved.root_source_id AND g.source_epoch<saved.source_epoch
      AND EXISTS(SELECT 1 FROM lodge_private.access_record_holds h WHERE h.project_id=t.project_id
        AND h.target_kind=t.target_kind AND h.target_id=t.target_id AND h.source_kind='maintenance'
        AND h.rule_id=g.id AND h.instance_id='00000000-0000-0000-0000-000000000000'::uuid)
    GROUP BY t.project_id,t.target_kind,t.target_id
    ON CONFLICT(generation_id,project_id,target_kind,target_id) DO UPDATE SET operations=ARRAY(
        SELECT DISTINCT operation FROM unnest(access_generation_targets.operations||EXCLUDED.operations) operation ORDER BY operation);
    INSERT INTO lodge_private.access_record_holds(project_id,target_kind,target_id,source_kind,rule_id,instance_id,operations)
    SELECT t.project_id,t.target_kind,t.target_id,'maintenance',saved.id,
        '00000000-0000-0000-0000-000000000000'::uuid,t.operations
    FROM lodge_private.access_generation_targets t WHERE t.generation_id=saved.id
    ON CONFLICT(project_id,target_kind,target_id,source_kind,rule_id,instance_id)
    DO UPDATE SET operations=EXCLUDED.operations;
    SELECT count(*) INTO total FROM lodge_private.access_generation_targets WHERE generation_id=saved.id;
    RETURN total;
END
$fn$;

CREATE FUNCTION lodge_private.hold_access_generation_targets(p_generation uuid,p_targets jsonb) RETURNS bigint
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF jsonb_typeof(p_targets) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Generation targets must be a complete array' USING ERRCODE='22023';
    END IF;
    IF EXISTS(SELECT 1 FROM jsonb_to_recordset(p_targets)
        t(project_id uuid,target_kind text,target_id uuid,operations text[])
        WHERE project_id IS NULL OR target_kind IS NULL OR target_kind=''
            OR target_id IS NULL OR operations IS NULL OR cardinality(operations)=0
            OR array_position(operations,NULL) IS NOT NULL
            OR NOT operations<@ARRAY['read','write','export','embed','agent','aggregate']::text[]) THEN
        RAISE EXCEPTION 'Every generation target needs its exact protected operations' USING ERRCODE='22023';
    END IF;
    PERFORM 1 FROM lodge_private.access_source_generations g
    JOIN lodge_private.access_source_heads h ON h.adapter=g.adapter AND h.root_source_id=g.root_source_id
        AND h.current_generation=g.id AND h.source_epoch=g.source_epoch
    WHERE g.id=p_generation AND g.prepared_at IS NULL AND g.created_transaction=pg_current_xact_id();
    IF NOT FOUND THEN RAISE EXCEPTION 'Generation preparation is immutable' USING ERRCODE='42501'; END IF;
    INSERT INTO lodge_private.access_generation_targets(generation_id,project_id,target_kind,target_id,operations)
    SELECT p_generation,project_id,target_kind,target_id,array_agg(DISTINCT operation ORDER BY operation)
    FROM jsonb_to_recordset(p_targets) t(project_id uuid,target_kind text,target_id uuid,operations text[])
    CROSS JOIN LATERAL unnest(operations) operation GROUP BY project_id,target_kind,target_id
    ON CONFLICT(generation_id,project_id,target_kind,target_id) DO UPDATE SET operations=ARRAY(
        SELECT DISTINCT operation FROM unnest(access_generation_targets.operations||EXCLUDED.operations) operation ORDER BY operation);
    RETURN lodge_private.hold_access_generation_rows(p_generation);
END
$fn$;

CREATE FUNCTION lodge_private.seal_access_generation_preparation(p_generation uuid,p_expected bigint) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF p_expected IS NULL OR p_expected<0
        OR p_expected<>(SELECT count(*) FROM lodge_private.access_generation_targets WHERE generation_id=p_generation)
        OR EXISTS(SELECT 1 FROM lodge_private.access_generation_targets t WHERE t.generation_id=p_generation
            AND NOT EXISTS(SELECT 1 FROM lodge_private.access_record_holds h WHERE h.project_id=t.project_id
                AND h.target_kind=t.target_kind AND h.target_id=t.target_id AND h.source_kind='maintenance'
                AND h.rule_id=p_generation AND h.instance_id='00000000-0000-0000-0000-000000000000'::uuid
                AND t.operations<@h.operations)) THEN
        RAISE EXCEPTION 'Generation protection is incomplete' USING ERRCODE='42501';
    END IF;
    UPDATE lodge_private.access_source_generations g SET prepared_at=clock_timestamp()
    FROM lodge_private.access_source_heads h WHERE g.id=p_generation AND h.adapter=g.adapter
        AND h.root_source_id=g.root_source_id AND h.current_generation=g.id AND h.source_epoch=g.source_epoch
        AND g.created_transaction=pg_current_xact_id() AND g.prepared_at IS NULL;
    IF NOT FOUND THEN RAISE EXCEPTION 'Generation preparation changed' USING ERRCODE='42501'; END IF;
END
$fn$;

CREATE FUNCTION lodge_private.access_generation_current(p_generation uuid,p_work uuid,p_attempt integer) RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM lodge_private.access_source_generations g
        JOIN lodge_private.access_source_heads h ON h.adapter=g.adapter AND h.root_source_id=g.root_source_id
            AND h.current_generation=g.id AND h.source_epoch=g.source_epoch
        JOIN public.access_work w ON w.id=g.work_id AND w.id=p_work AND w.kind='source_propagate'
            AND w.payload->>'adapter'=g.adapter AND w.payload->>'generation_id'=g.id::text
            AND w.attempts=p_attempt AND w.status='running' AND w.lease_until>statement_timestamp()
        WHERE g.id=p_generation AND g.prepared_at IS NOT NULL)
$fn$;
CREATE FUNCTION lodge_private.register_access_generation_writer(p_generation uuid,p_work uuid,p_attempt integer)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT lodge_private.access_generation_current(p_generation,p_work,p_attempt) THEN
        RAISE EXCEPTION 'Generation was cancelled, superseded or lost its lease' USING ERRCODE='42501';
    END IF;
    DELETE FROM lodge_private.access_generation_writers WHERE ctid IN (
        SELECT ctid FROM lodge_private.access_generation_writers WHERE backend_pid=pg_backend_pid()
            AND transaction_id<>pg_current_xact_id() FOR UPDATE SKIP LOCKED);
    DELETE FROM lodge_private.access_generation_writers WHERE ctid IN (
        SELECT ctid FROM lodge_private.access_generation_writers WHERE created_at<clock_timestamp()-interval '1 day'
            LIMIT 1000 FOR UPDATE SKIP LOCKED);
    INSERT INTO lodge_private.access_generation_writers(backend_pid,transaction_id,generation_id,work_id,attempt)
    VALUES(pg_backend_pid(),pg_current_xact_id(),p_generation,p_work,p_attempt) ON CONFLICT DO NOTHING;
END
$fn$;
CREATE FUNCTION lodge_private.access_generation_writer(p_generation uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM lodge_private.access_generation_writers w
        WHERE w.backend_pid=pg_backend_pid() AND w.transaction_id=pg_current_xact_id()
          AND w.generation_id=p_generation
          AND lodge_private.access_generation_current(w.generation_id,w.work_id,w.attempt))
$fn$;
CREATE FUNCTION lodge_private.complete_access_generation(p_generation uuid,p_work uuid,p_attempt integer) RETURNS void
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved lodge_private.access_source_generations%ROWTYPE;
BEGIN
    SELECT * INTO STRICT saved FROM lodge_private.access_source_generations WHERE id=p_generation;
    PERFORM 1 FROM lodge_private.access_source_heads h WHERE h.adapter=saved.adapter
        AND h.root_source_id=saved.root_source_id AND h.current_generation=saved.id
        AND h.source_epoch=saved.source_epoch FOR UPDATE NOWAIT;
    IF NOT FOUND OR NOT lodge_private.access_generation_writer(p_generation)
        OR NOT lodge_private.access_generation_current(p_generation,p_work,p_attempt) THEN
        RAISE EXCEPTION 'Generation publication changed' USING ERRCODE='42501';
    END IF;
    -- The work lock is last, after the adapter has checked/locked its source.
    PERFORM 1 FROM public.access_work WHERE id=p_work AND attempts=p_attempt
        AND status='running' AND lease_until>statement_timestamp() FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Generation was cancelled or lost its lease' USING ERRCODE='42501'; END IF;
    DELETE FROM lodge_private.access_record_holds h USING lodge_private.access_source_generations old
    WHERE old.adapter=saved.adapter AND old.root_source_id=saved.root_source_id
        AND old.source_epoch<=saved.source_epoch AND h.source_kind='maintenance' AND h.rule_id=old.id
        AND h.instance_id='00000000-0000-0000-0000-000000000000'::uuid;
    UPDATE lodge_private.access_source_generations SET published_at=coalesce(published_at,clock_timestamp()) WHERE id=saved.id;
END
$fn$;
-- A caller cannot commit the source change after enqueueing work but before
-- capturing every affected target's protection in that same transaction. The
-- check runs at commit as the request role, which cannot read these tables.
CREATE FUNCTION lodge_private.require_prepared_access_generation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF EXISTS(SELECT 1 FROM lodge_private.access_source_heads h
        JOIN lodge_private.access_source_generations g ON g.id=h.current_generation
        WHERE h.adapter=NEW.adapter AND h.root_source_id=NEW.root_source_id
          AND g.prepared_at IS NULL) THEN
        RAISE EXCEPTION 'Source propagation protection must be prepared before commit' USING ERRCODE='42501';
    END IF;
    RETURN NULL;
END
$fn$;
CREATE CONSTRAINT TRIGGER access_generation_prepared AFTER INSERT OR UPDATE ON lodge_private.access_source_heads
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION lodge_private.require_prepared_access_generation();
REVOKE ALL ON FUNCTION lodge_private.stage_access_generation(text,uuid,uuid,uuid,jsonb,jsonb,uuid,boolean),
    lodge_private.hold_access_generation_targets(uuid,jsonb),lodge_private.hold_access_generation_rows(uuid),lodge_private.seal_access_generation_preparation(uuid,bigint),
    lodge_private.access_generation_current(uuid,uuid,integer),lodge_private.register_access_generation_writer(uuid,uuid,integer),
    lodge_private.access_generation_writer(uuid),lodge_private.complete_access_generation(uuid,uuid,integer),
    lodge_private.require_prepared_access_generation() FROM PUBLIC;
