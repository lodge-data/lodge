-- The source queue uses the existing exact-key operator job surface. Cancelling
-- propagation leaves every hold in place; only a current generation can retry.
CREATE OR REPLACE FUNCTION lodge_private.marking_work_scope(p_project uuid,p_key uuid,p_work uuid)
RETURNS text LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN w.kind='source_propagate' AND EXISTS(
            SELECT 1 FROM lodge_private.access_source_generations g
            JOIN lodge_private.steward_markings s ON s.id=g.root_source_id
            WHERE g.work_id=w.id AND g.adapter='marking' AND s.project_id=p_project AND s.key_id=p_key
              AND w.payload->>'adapter'='marking' AND w.payload->>'generation_id'=g.id::text) THEN 'propagate'
        WHEN w.kind='input_approve' AND EXISTS(SELECT 1 FROM lodge_private.sealed_requirements s
            WHERE s.id::text=w.payload->>'sealed_floor_id' AND s.project_id=p_project AND s.key_id=p_key) THEN 'remove'
        WHEN w.kind='rule_apply' AND EXISTS(SELECT 1 FROM public.access_rules r
            WHERE r.id=w.rule_id AND r.project_id=p_project
                AND r.managed_for LIKE 'marking-clearance:'||p_key::text||':%'
                AND r.kind='grant' AND r.definition->'clearances'=jsonb_build_array(p_key)
                AND r.definition->'scopes'='[]'::jsonb) THEN 'grant' END
    FROM public.access_work w WHERE w.id=p_work AND w.project_id=p_project
$fn$;

CREATE FUNCTION lodge_private.marking_work_authorized(p_project uuid,p_key uuid,p_actor uuid,p_work uuid)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE WHEN scope='propagate' THEN
        lodge_private.key_action_authorized(p_project,p_key,p_actor,'assign')
        OR lodge_private.key_action_authorized(p_project,p_key,p_actor,'remove')
        ELSE lodge_private.key_action_authorized(p_project,p_key,p_actor,scope) END
    FROM (SELECT lodge_private.marking_work_scope(p_project,p_key,p_work) AS scope) permission
$fn$;
REVOKE ALL ON FUNCTION lodge_private.marking_work_authorized(uuid,uuid,uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.marking_work_metadata(p_project uuid,p_key uuid,p_work uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',w.id,'kind',w.kind,'rule_id',w.rule_id,'status',w.status,
        'processed',w.processed,'total',w.total,'created_at',w.created_at,'finished_at',w.finished_at,
        'cursor',CASE WHEN w.kind='source_propagate' THEN CASE w.cursor
            WHEN 'withdraw' THEN 'Withdrawing previous source restrictions'
            WHEN 'expand' THEN 'Applying source restrictions'
            WHEN 'Published' THEN 'Source restrictions applied'
            ELSE 'Source restrictions queued' END
            WHEN w.kind='input_approve' THEN 'Checking removal approvals' ELSE 'Applying clearance' END,
        'error',CASE WHEN w.error IS NOT NULL THEN 'Application failed. Review the current source and authority before retrying.' END,
        'result',CASE WHEN w.status='succeeded' THEN jsonb_build_object('completed',true) END)
    FROM public.access_work w WHERE w.id=p_work AND w.project_id=p_project
        AND lodge_private.marking_work_scope(p_project,p_key,w.id) IS NOT NULL
$fn$;

DO $job_adapter$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.operate_marking_work(uuid,uuid,uuid,text,jsonb)'::regprocedure);
    changed:=replace(definition,
        'lodge_private.key_action_authorized(p_project,p_key,p_actor,lodge_private.marking_work_scope(p_project,p_key,w.id))',
        'lodge_private.marking_work_authorized(p_project,p_key,p_actor,w.id)');
    changed:=replace(changed,
        'needed IS NULL OR NOT lodge_private.key_action_authorized(p_project,p_key,p_actor,needed)',
        'needed IS NULL OR NOT lodge_private.marking_work_authorized(p_project,p_key,p_actor,identifier)');
    changed:=replace(changed,
        'IF job.status IN (''failed'',''cancelled'') THEN',
        'IF job.status IN (''failed'',''cancelled'') THEN
            IF job.kind=''source_propagate'' AND NOT EXISTS(
                SELECT 1 FROM lodge_private.access_source_generations g
                JOIN lodge_private.access_source_heads h ON h.adapter=g.adapter AND h.root_source_id=g.root_source_id
                    AND h.current_generation=g.id AND h.source_epoch=g.source_epoch
                WHERE g.work_id=job.id AND g.adapter=''marking'' AND g.published_at IS NULL) THEN
                RAISE EXCEPTION ''The source changed. Review its current version.'' USING ERRCODE=''42501'';
            END IF;');
    IF changed=definition THEN RAISE EXCEPTION 'Marking work receiver inventory changed'; END IF;
    EXECUTE changed;
END
$job_adapter$;
