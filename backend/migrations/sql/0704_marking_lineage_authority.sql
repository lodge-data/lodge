-- Identity evidence grants no write power. The statement guard derives each
-- actual source/key and checks current REMOVE authority at the mutation itself.
CREATE TABLE lodge_private.marking_lineage_actors (
    backend_pid integer NOT NULL,
    transaction_id xid8 NOT NULL,
    actor_id uuid NOT NULL,
    tenant_id uuid,
    worker jsonb CHECK(worker IS NULL OR jsonb_typeof(worker)='object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(backend_pid,transaction_id)
);
ALTER TABLE lodge_private.marking_lineage_actors ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.marking_lineage_actors FROM PUBLIC;
CREATE FUNCTION lodge_private.admit_marking_lineage_actor(p_actor uuid,p_tenant uuid,p_worker jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    DELETE FROM lodge_private.marking_lineage_actors WHERE ctid IN (
        SELECT ctid FROM lodge_private.marking_lineage_actors WHERE backend_pid=pg_backend_pid()
          AND transaction_id<>pg_current_xact_id() FOR UPDATE SKIP LOCKED);
    DELETE FROM lodge_private.marking_lineage_actors WHERE ctid IN (
        SELECT ctid FROM lodge_private.marking_lineage_actors WHERE created_at<clock_timestamp()-interval '1 day'
        LIMIT 1000 FOR UPDATE SKIP LOCKED);
    INSERT INTO lodge_private.marking_lineage_actors(backend_pid,transaction_id,actor_id,tenant_id,worker)
    VALUES(pg_backend_pid(),pg_current_xact_id(),p_actor,p_tenant,p_worker)
    ON CONFLICT(backend_pid,transaction_id) DO UPDATE SET actor_id=EXCLUDED.actor_id,tenant_id=EXCLUDED.tenant_id,
        worker=CASE WHEN marking_lineage_actors.actor_id=EXCLUDED.actor_id
            THEN coalesce(EXCLUDED.worker,marking_lineage_actors.worker) ELSE EXCLUDED.worker END;
    RETURN jsonb_build_object('admitted',true);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.admit_marking_lineage_actor(uuid,uuid,jsonb) FROM PUBLIC;

CREATE FUNCTION lodge_private.marking_lineage_worker_current(p_actor lodge_private.marking_lineage_actors,p_edge jsonb)
RETURNS boolean LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT p_actor.worker IS NULL OR EXISTS(
        SELECT 1 FROM public.tabular_ontology_materialization_runs r
        JOIN public.projects p ON p.id=r.project_id
        WHERE r.id=(p_actor.worker->>'run')::uuid AND r.project_id=(p_actor.worker->>'project')::uuid
          AND r.tenant_id IS NOT DISTINCT FROM p_actor.tenant_id AND p.tenant_id IS NOT DISTINCT FROM p_actor.tenant_id
          AND r.lease_token=(p_actor.worker->>'lease')::uuid AND r.lease_expires_at>statement_timestamp()
          AND r.status IN ('running','stalled') AND r.cancel_requested_at IS NULL
          AND (r.deadline_at IS NULL OR r.deadline_at>statement_timestamp())
          AND (r.actor_id=p_actor.actor_id OR (r.actor_id IS NULL AND jsonb_array_length(p_actor.worker->'approvals')>0))
          AND (jsonb_array_length(p_actor.worker->'approvals')=0 OR EXISTS(
            SELECT 1 FROM public.access_input_approvals a
            WHERE a.id IN(SELECT value::uuid FROM jsonb_array_elements_text(p_actor.worker->'approvals'))
              AND a.actor_id=p_actor.actor_id AND a.project_id=r.project_id
              AND (lodge_private.grant_input_source_approval(r.project_id,a.rule_id,'asset_edge',p_edge)=a.id
                OR lodge_private.grant_input_source_approval(r.project_id,a.rule_id,p_edge->>'upstream_kind',
                    jsonb_build_object('id',p_edge->>'upstream_id'))=a.id
                OR lodge_private.grant_input_source_approval(r.project_id,a.rule_id,p_edge->>'downstream_kind',
                    jsonb_build_object('id',p_edge->>'downstream_id'))=a.id)))
        FOR SHARE OF r NOWAIT
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_lineage_worker_current(lodge_private.marking_lineage_actors,jsonb) FROM PUBLIC;
DO $actor_receiver$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_operate_marking(text,text)'::regprocedure);
    changed:=replace(definition,'IF action=''projects'' THEN',
        'IF action=''lineage.actor'' THEN
             RETURN lodge_private.admit_marking_lineage_actor(actor,tenant,args->''worker'');
         END IF;
         IF action=''projects'' THEN');
    IF changed=definition THEN RAISE EXCEPTION 'Signed marking identity inventory changed'; END IF;
    EXECUTE changed;
END
$actor_receiver$;
