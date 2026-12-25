-- Resolution sources are reviewed as exact membership and field evidence. The
-- snapshots stay private; the API exposes accountability and job state only.
CREATE TABLE lodge_private.resolution_input_reviews (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    tenant_id uuid,
    rule_id uuid NOT NULL,
    source_kind text NOT NULL DEFAULT 'revision' CHECK(source_kind IN ('revision','claims')),
    revision_id uuid,
    run_id uuid,
    requested_by uuid NOT NULL,
    revision_snapshot jsonb NOT NULL,
    rule_versions jsonb NOT NULL DEFAULT '{}'::jsonb,
    previous_revision_id uuid,
    input_count bigint NOT NULL DEFAULT 0,
    evidence_digest text,
    preview_work_id uuid NOT NULL,
    apply_work_id uuid,
    preview_completed_at timestamptz,
    approved_by uuid,
    approved_at timestamptz,
    applied_at timestamptz,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK((source_kind='revision' AND revision_id IS NOT NULL AND run_id IS NULL)
       OR (source_kind='claims' AND run_id IS NOT NULL AND revision_id IS NULL))
);
CREATE INDEX ix_resolution_input_reviews_project ON lodge_private.resolution_input_reviews(project_id,rule_id,created_at);
CREATE TABLE lodge_private.resolution_review_inputs (
    review_id uuid NOT NULL REFERENCES lodge_private.resolution_input_reviews(id) ON DELETE CASCADE,
    target_kind text NOT NULL,
    target_id uuid NOT NULL,
    facts jsonb NOT NULL,
    PRIMARY KEY(review_id,target_kind,target_id)
);
CREATE TABLE lodge_private.resolution_review_pairs (
    review_id uuid NOT NULL REFERENCES lodge_private.resolution_input_reviews(id) ON DELETE CASCADE,
    plane text NOT NULL CHECK(plane IN ('new','previous')),
    member_id uuid NOT NULL,
    canonical_id uuid NOT NULL,
    PRIMARY KEY(review_id,plane,member_id)
);
CREATE TABLE lodge_private.resolution_review_changes (
    review_id uuid NOT NULL REFERENCES lodge_private.resolution_input_reviews(id) ON DELETE CASCADE,
    target_kind text NOT NULL CHECK(target_kind IN ('namespace','claim')),
    target_id uuid NOT NULL,
    before_row jsonb,
    after_row jsonb,
    PRIMARY KEY(review_id,target_kind,target_id),
    CHECK(before_row IS NOT NULL OR after_row IS NOT NULL)
);
ALTER TABLE lodge_private.resolution_input_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.resolution_review_inputs ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.resolution_review_pairs ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.resolution_review_changes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.resolution_input_reviews,lodge_private.resolution_review_inputs,lodge_private.resolution_review_pairs,lodge_private.resolution_review_changes FROM PUBLIC;

CREATE FUNCTION lodge_private.resolution_revision_snapshot(p_revision uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('id',r.id,'project_id',r.project_id,'tenant_id',r.tenant_id,
        'branch',r.project_branch_id,'number',r.revision_number,'parent',r.parent_revision_id,
        'source_kind',r.source_kind,'source_run',r.source_run_id,'signature',r.graph_signature)
    FROM public.entity_graph_revisions r WHERE r.id=p_revision
$fn$;
REVOKE ALL ON FUNCTION lodge_private.resolution_revision_snapshot(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.resolution_claim_snapshot(p_run uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object('run',to_jsonb(r)-ARRAY['updated_at','progress','counts','error_text','started_at','completed_at']::text[],
        'contract',to_jsonb(c)) FROM public.entity_resolution_runs r
    JOIN public.entity_resolution_contracts c ON c.id=r.contract_id AND c.enabled
      AND (c.project_id IS NULL OR c.project_id=r.project_id)
      AND (c.tenant_id IS NULL OR c.tenant_id IS NOT DISTINCT FROM r.tenant_id)
      AND c.version=r.contract_version
    WHERE r.id=p_run AND r.status NOT IN ('queued','running','cancelling')
$fn$;
REVOKE ALL ON FUNCTION lodge_private.resolution_claim_snapshot(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_request_resolution_claim_review(p_project uuid,p_rule uuid,p_version integer,p_run uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE review uuid:=gen_random_uuid(); job uuid:=gen_random_uuid(); project_tenant uuid; snapshot jsonb; actor uuid;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    SELECT tenant_id INTO project_tenant FROM public.projects WHERE id=p_project;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    snapshot:=lodge_private.resolution_claim_snapshot(p_run);
    IF snapshot IS NULL OR (snapshot#>>'{run,project_id}')::uuid IS DISTINCT FROM p_project
       OR (snapshot#>>'{run,tenant_id}')::uuid IS DISTINCT FROM project_tenant
       OR NOT EXISTS(SELECT 1 FROM public.access_rules WHERE id=p_rule AND project_id=p_project AND enabled AND version=p_version)
    THEN RAISE EXCEPTION 'The rule or resolution run changed' USING ERRCODE='23514'; END IF;
    INSERT INTO lodge_private.resolution_input_reviews(id,project_id,tenant_id,rule_id,source_kind,run_id,requested_by,revision_snapshot,preview_work_id,rule_versions)
    VALUES(review,p_project,project_tenant,p_rule,'claims',p_run,actor,snapshot,job,coalesce((
        SELECT jsonb_object_agg(id::text,jsonb_build_object('version',version,'definition',definition)) FROM public.access_rules
        WHERE project_id=p_project AND enabled AND watch_kinds && ARRAY['entity','relationship']
          AND coalesce(definition->>'target','record')='record'
    ),'{}'::jsonb));
    INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
    VALUES(job,project_tenant,p_project,'input_approve',jsonb_build_object('resolution_review_id',review,'action','preview'),actor);
    RETURN review;
END
$fn$;

CREATE FUNCTION lodge_request_resolution_input_review(p_project uuid,p_rule uuid,p_version integer,p_revision uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE review uuid:=gen_random_uuid(); job uuid:=gen_random_uuid(); project_tenant uuid; snapshot jsonb; actor uuid;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    SELECT tenant_id INTO project_tenant FROM public.projects WHERE id=p_project;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    snapshot:=lodge_private.resolution_revision_snapshot(p_revision);
    IF snapshot IS NULL OR (snapshot->>'project_id')::uuid IS DISTINCT FROM p_project
       OR NOT EXISTS(SELECT 1 FROM public.access_rules WHERE id=p_rule AND project_id=p_project AND enabled AND version=p_version)
    THEN RAISE EXCEPTION 'The rule or resolution source changed' USING ERRCODE='23514'; END IF;
    INSERT INTO lodge_private.resolution_input_reviews(id,project_id,tenant_id,rule_id,revision_id,requested_by,revision_snapshot,preview_work_id,rule_versions)
    VALUES(review,p_project,project_tenant,p_rule,p_revision,actor,snapshot,job,coalesce((
        SELECT jsonb_object_agg(id::text,jsonb_build_object('version',version,'definition',definition)) FROM public.access_rules
        WHERE project_id=p_project AND enabled AND watch_kinds && ARRAY['entity','relationship']
          AND coalesce(definition->>'target','record')='record'
    ),'{}'::jsonb));
    INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
    VALUES(job,project_tenant,p_project,'input_approve',jsonb_build_object('resolution_review_id',review,'action','preview'),actor);
    RETURN review;
END
$fn$;

CREATE FUNCTION lodge_approve_resolution_input_review(p_project uuid,p_rule uuid,p_review uuid,p_digest text)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE review lodge_private.resolution_input_reviews%ROWTYPE; job uuid:=gen_random_uuid(); actor uuid;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    SELECT * INTO review FROM lodge_private.resolution_input_reviews WHERE id=p_review AND project_id=p_project AND rule_id=p_rule FOR UPDATE;
    IF review.id IS NULL OR review.revoked_at IS NOT NULL OR review.preview_completed_at IS NULL
       OR review.evidence_digest IS DISTINCT FROM p_digest OR review.approved_at IS NOT NULL
       OR NOT EXISTS(SELECT 1 FROM public.access_work WHERE id=review.preview_work_id AND status='succeeded')
    THEN RAISE EXCEPTION 'Review the completed current source evidence before applying' USING ERRCODE='23514'; END IF;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    UPDATE lodge_private.resolution_input_reviews SET approved_by=actor,approved_at=now(),apply_work_id=job WHERE id=p_review;
    INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
    VALUES(job,review.tenant_id,p_project,'input_approve',jsonb_build_object('resolution_review_id',p_review,'action','apply'),actor);
    RETURN job;
END
$fn$;

CREATE FUNCTION lodge_revoke_resolution_input_review(p_project uuid,p_rule uuid,p_review uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE review lodge_private.resolution_input_reviews%ROWTYPE;
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    UPDATE lodge_private.resolution_input_reviews SET revoked_at=coalesce(revoked_at,now())
      WHERE id=p_review AND project_id=p_project AND rule_id=p_rule RETURNING * INTO review;
    IF review.id IS NULL THEN RETURN false; END IF;
    UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END
      WHERE id IN (review.preview_work_id,review.apply_work_id) AND status IN ('queued','running');
    RETURN true;
END
$fn$;

CREATE FUNCTION lodge_resolution_input_reviews(p_project uuid,p_rule uuid,p_limit integer,p_offset integer)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'read',p_project::text) THEN
        RAISE EXCEPTION 'Access administration read admission required' USING ERRCODE='42501';
    END IF;
    IF p_limit NOT BETWEEN 1 AND 100 OR p_offset<0 THEN RAISE EXCEPTION 'Invalid review page'; END IF;
    RETURN jsonb_build_object('total',(SELECT count(*) FROM lodge_private.resolution_input_reviews WHERE project_id=p_project AND rule_id=p_rule),
      'reviews',coalesce((SELECT jsonb_agg(item) FROM (
        SELECT r.id,r.source_kind,r.revision_id,r.run_id,r.requested_by,r.preview_completed_at,r.approved_at,r.applied_at,r.revoked_at,
          r.created_at,r.input_count,r.evidence_digest,r.preview_work_id,r.apply_work_id,
          CASE WHEN r.source_kind='claims' THEN 'Identifiers: '||run.entity_type_name
            ELSE coalesce(g.label,'Resolution '||g.revision_number::text) END AS source_name,
          coalesce(u.display_name,u.email) AS requested_by_name,
          preview.status AS preview_status,apply.status AS apply_status,
          coalesce(apply.processed,preview.processed,0) AS processed,
          coalesce(apply.cursor,preview.cursor) AS phase
        FROM lodge_private.resolution_input_reviews r
          LEFT JOIN public.entity_graph_revisions g ON g.id=r.revision_id AND g.project_id=r.project_id
          LEFT JOIN public.entity_resolution_runs run ON run.id=r.run_id AND run.project_id=r.project_id
          LEFT JOIN public.users u ON u.id=r.requested_by
          LEFT JOIN public.access_work preview ON preview.id=r.preview_work_id
          LEFT JOIN public.access_work apply ON apply.id=r.apply_work_id
        WHERE r.project_id=p_project AND r.rule_id=p_rule ORDER BY r.created_at DESC,r.id LIMIT p_limit OFFSET p_offset
      ) item),'[]'::jsonb));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_request_resolution_input_review(uuid,uuid,integer,uuid),
    lodge_request_resolution_claim_review(uuid,uuid,integer,uuid),
    lodge_approve_resolution_input_review(uuid,uuid,uuid,text),
    lodge_revoke_resolution_input_review(uuid,uuid,uuid),lodge_resolution_input_reviews(uuid,uuid,integer,integer) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_request_resolution_input_review(uuid,uuid,integer,uuid),
      lodge_request_resolution_claim_review(uuid,uuid,integer,uuid),
      lodge_approve_resolution_input_review(uuid,uuid,uuid,text),lodge_revoke_resolution_input_review(uuid,uuid,uuid),
      lodge_resolution_input_reviews(uuid,uuid,integer,integer) TO lodge_app;
END IF; END $grant$;
