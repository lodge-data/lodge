-- Only immutable, explicitly certified weights are shared. Inputs and outputs remain local.
CREATE TABLE public.platform_model_publications (
    id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    name varchar(256) NOT NULL,
    role varchar(64) NOT NULL CHECK(role IN ('entity_encoder','resolution_scorer')),
    state varchar(32) NOT NULL CHECK(state IN ('available','unavailable')),
    unavailable_reason text,
    specification jsonb NOT NULL,
    provider_identity jsonb NOT NULL,
    certification jsonb NOT NULL,
    digest varchar(64) NOT NULL,
    published_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    withdrawn_at timestamptz
);
ALTER TABLE public.platform_model_publications ENABLE ROW LEVEL SECURITY;
CREATE POLICY publication_read ON public.platform_model_publications FOR SELECT USING(true);
CREATE POLICY publication_insert ON public.platform_model_publications AS RESTRICTIVE
    FOR INSERT WITH CHECK(false);
CREATE POLICY publication_update ON public.platform_model_publications AS RESTRICTIVE
    FOR UPDATE USING(false);
CREATE POLICY publication_delete ON public.platform_model_publications AS RESTRICTIVE
    FOR DELETE USING(false);

CREATE TABLE public.platform_model_bindings (
    deployment_id uuid PRIMARY KEY REFERENCES public.model_deployments(id) ON DELETE CASCADE,
    publication_id uuid NOT NULL REFERENCES public.platform_model_publications(id) ON DELETE RESTRICT,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    tenant_id uuid,
    project_branch_id uuid REFERENCES public.project_branches(id) ON DELETE CASCADE,
    publication_digest varchar(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX ix_platform_model_bindings_tenant_id ON public.platform_model_bindings(tenant_id);
CREATE INDEX ix_platform_model_bindings_project_branch_id ON public.platform_model_bindings(project_branch_id);
CREATE INDEX ix_platform_model_bindings_publication ON public.platform_model_bindings(publication_id);
ALTER TABLE public.platform_model_bindings ENABLE ROW LEVEL SECURITY;
CREATE POLICY binding_scope ON public.platform_model_bindings AS RESTRICTIVE USING(
    tenant_id IS NOT DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')::uuid
) WITH CHECK(
    tenant_id IS NOT DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')::uuid
);
CREATE POLICY binding_no_update ON public.platform_model_bindings AS RESTRICTIVE
    FOR UPDATE USING(false);
CREATE POLICY binding_no_delete ON public.platform_model_bindings AS RESTRICTIVE
    FOR DELETE USING(false);

CREATE FUNCTION lodge_private.model_publication_identity(p_kind text,p_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce((SELECT jsonb_build_object('publication',jsonb_build_object(
        'id',b.publication_id,'digest',b.publication_digest))
        FROM public.platform_model_bindings b WHERE b.deployment_id=CASE
            WHEN p_kind='deployment' THEN p_id ELSE
                (SELECT deployment_id FROM public.model_inference_requests WHERE id=p_id) END),
        '{}'::jsonb)
$fn$;
REVOKE ALL ON FUNCTION lodge_private.model_publication_identity(text,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.model_publication_profile(p_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT jsonb_build_object(
        'provider',provider,
        'region',region,
        'runtime_kind',runtime_kind,
        'workload_profile_name',workload_profile_name,
        'accelerator_name',accelerator_name,
        'accelerator_count',accelerator_count,
        'accelerator_memory_mib',accelerator_memory_mib,
        'cpu_millicores',cpu_millicores,
        'memory_mib',memory_mib,
        'cpu_rate_microusd_per_second',cpu_rate_microusd_per_second,
        'memory_gib_rate_microusd_per_second',memory_gib_rate_microusd_per_second,
        'gpu_rate_microusd_per_second',gpu_rate_microusd_per_second,
        'request_timeout_seconds',request_timeout_seconds,
        'max_request_rows',max_request_rows,
        'max_request_bytes',max_request_bytes,
        'concurrent_requests',concurrent_requests,
        'max_replicas',max_replicas)
    FROM public.model_serving_profiles WHERE id=p_id
$fn$;
REVOKE ALL ON FUNCTION lodge_private.model_publication_profile(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.require_model_publication(p_kind text,p_id uuid,p_command text)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE b public.platform_model_bindings%ROWTYPE; p public.platform_model_publications%ROWTYPE;
    d public.model_deployments%ROWTYPE; v public.model_versions%ROWTYPE;
    m public.model_assets%ROWTYPE; provider public.model_deployments%ROWTYPE;
    profile public.model_serving_profiles%ROWTYPE; origin_profile public.model_serving_profiles%ROWTYPE;
    policy public.model_inference_policies%ROWTYPE; inferred public.model_inference_requests%ROWTYPE;
    ceiling bigint; active bigint; recent bigint; daily bigint; spent bigint; baseline bigint;
BEGIN
    SELECT * INTO b FROM public.platform_model_bindings WHERE deployment_id=CASE
        WHEN p_kind='deployment' THEN p_id ELSE
            (SELECT deployment_id FROM public.model_inference_requests WHERE id=p_id) END;
    IF NOT FOUND THEN RETURN; END IF;
    SELECT * INTO p FROM public.platform_model_publications WHERE id=b.publication_id FOR SHARE;
    SELECT * INTO d FROM public.model_deployments WHERE id=b.deployment_id;
    SELECT * INTO v FROM public.model_versions WHERE id=d.model_version_id;
    SELECT * INTO m FROM public.model_assets WHERE id=d.model_id;
    IF p.id IS NULL OR b.publication_digest IS DISTINCT FROM p.digest
      OR b.project_id IS DISTINCT FROM d.project_id OR b.tenant_id IS DISTINCT FROM d.tenant_id
      OR b.project_branch_id IS DISTINCT FROM d.project_branch_id
      OR v.project_id IS DISTINCT FROM d.project_id OR v.tenant_id IS DISTINCT FROM d.tenant_id
      OR v.project_branch_id IS DISTINCT FROM d.project_branch_id OR v.model_id<>d.model_id
      OR v.source_kind<>'managed_import' OR v.runtime_kind<>'approved_custom'
      OR v.artifact_sha256 IS DISTINCT FROM p.specification->>'artifact_sha256'
      OR v.environment_lock_sha256 IS DISTINCT FROM p.certification#>>'{model_identity,environment_lock_sha256}'
      OR v.manifest_sha256 IS DISTINCT FROM p.certification#>>'{model_identity,manifest_sha256}'
      OR v.training_summary#>>'{managed_registration,specification}' IS NULL
      OR (v.training_summary#>>'{managed_registration,specification}')::jsonb IS DISTINCT FROM p.specification
      OR m.training_spec->'manifest' IS DISTINCT FROM p.specification->'manifest'
      OR m.release_policy->(p.role)->'enabled' IS DISTINCT FROM 'true'::jsonb
      OR m.release_policy->(p.role)->>'served_model_id' IS DISTINCT FROM p.specification->>'served_model_id'
      OR d.provider_fqdn IS DISTINCT FROM p.provider_identity->>'fqdn'
      OR d.provider_app_name IS DISTINCT FROM p.provider_identity->>'app_name'
      OR d.serving_manifest_sha256 IS DISTINCT FROM p.provider_identity->>'serving_manifest_sha256'
      OR d.provider_resource_id IS NOT NULL THEN
        RAISE EXCEPTION 'Exact published artifact binding required' USING ERRCODE='42501'; END IF;
    IF p_command NOT IN ('register','capture_use') THEN RETURN; END IF;
    IF p.role='entity_encoder' AND m.release_policy#>'{entity_encoder,default}'='true'::jsonb
      AND EXISTS(SELECT 1 FROM public.model_assets other WHERE other.id<>m.id
        AND other.project_id=d.project_id AND other.tenant_id IS NOT DISTINCT FROM d.tenant_id
        AND (%DEFAULT_MODEL_SCOPE%)
        AND other.archived_at IS NULL
        AND other.release_policy#>'{entity_encoder,enabled}'='true'::jsonb
        AND other.release_policy#>'{entity_encoder,default}'='true'::jsonb) THEN
        RAISE EXCEPTION 'This project branch already has a default entity encoder' USING ERRCODE='55000';
    END IF;
    IF p.state<>'available' OR p.withdrawn_at IS NOT NULL
      OR p.certification->'eligible' IS DISTINCT FROM 'true'::jsonb
      OR v.state<>'approved' OR v.retired_at IS NOT NULL
      OR NOT public.lodge_model_publication_available(p.id) THEN
        RAISE EXCEPTION 'Published model certification unavailable' USING ERRCODE='55000'; END IF;
    SELECT * INTO provider FROM public.model_deployments
        WHERE id=(p.provider_identity->>'deployment_id')::uuid;
    IF provider.id IS NULL OR provider.status<>'ready'
      OR provider.model_version_id IS DISTINCT FROM (p.provider_identity->>'model_version_id')::uuid
      OR provider.provider_fqdn IS DISTINCT FROM d.provider_fqdn
      OR provider.serving_manifest_sha256 IS DISTINCT FROM d.serving_manifest_sha256
      OR EXISTS(SELECT 1 FROM public.platform_model_bindings WHERE deployment_id=provider.id) THEN
        RAISE EXCEPTION 'Certified provider deployment unavailable' USING ERRCODE='55000'; END IF;
    SELECT * INTO profile FROM public.model_serving_profiles WHERE id=d.serving_profile_id;
    SELECT * INTO origin_profile FROM public.model_serving_profiles WHERE id=provider.serving_profile_id;
    IF NOT profile.enabled OR NOT origin_profile.enabled
      OR lodge_private.model_publication_profile(profile.id)
        IS DISTINCT FROM p.provider_identity->'resource_profile'
      OR lodge_private.model_publication_profile(origin_profile.id)
        IS DISTINCT FROM p.provider_identity->'resource_profile' THEN
        RAISE EXCEPTION 'Consumer serving policy must permit the certified resource profile' USING ERRCODE='42501';
    END IF;
    SELECT * INTO policy FROM public.model_inference_policies
        WHERE id=provider.inference_policy_id FOR UPDATE;
    IF policy.id IS NULL OR NOT policy.enabled
      OR NOT policy.allowed_profile_ids ? provider.serving_profile_id::text
      OR NOT policy.allowed_regions ? provider.region THEN
        RAISE EXCEPTION 'Shared provider policy unavailable' USING ERRCODE='55000'; END IF;
    IF p_kind<>'inference' THEN RETURN; END IF;
    SELECT * INTO inferred FROM public.model_inference_requests WHERE id=p_id;
    ceiling:=ceil(profile.cpu_rate_microusd_per_second::numeric*profile.cpu_millicores
        *profile.request_timeout_seconds/1000)
      +ceil(profile.memory_gib_rate_microusd_per_second::numeric*profile.memory_mib
        *profile.request_timeout_seconds/1024)
      +profile.gpu_rate_microusd_per_second::bigint*profile.accelerator_count*profile.request_timeout_seconds;
    SELECT count(*) FILTER(WHERE r.status IN ('admitted','running')),
        count(*) FILTER(WHERE r.created_at>=clock_timestamp()-interval '1 minute'),
        count(*) FILTER(WHERE r.created_at>=date_trunc('day',clock_timestamp())),
        coalesce(sum(r.accrued_cost_microusd)
          FILTER(WHERE r.created_at>=date_trunc('month',clock_timestamp())),0)
      INTO active,recent,daily,spent FROM public.model_inference_requests r
      JOIN public.model_deployments used ON used.id=r.deployment_id
      LEFT JOIN public.platform_model_bindings linked ON linked.deployment_id=used.id
      LEFT JOIN public.platform_model_publications shared ON shared.id=linked.publication_id
      WHERE (used.inference_policy_id=policy.id
          OR shared.provider_identity->>'policy_id'=policy.id::text);
    SELECT coalesce(sum(coalesce(actual_cost_microusd,accrued_cost_microusd)),0) INTO baseline
      FROM public.model_deployments original
      WHERE original.tenant_id IS NOT DISTINCT FROM policy.tenant_id
        AND (policy.project_id IS NULL OR original.project_id=policy.project_id)
        AND original.created_at>=date_trunc('month',clock_timestamp())
        AND NOT EXISTS(SELECT 1 FROM public.platform_model_bindings WHERE deployment_id=original.id);
    IF active>policy.max_concurrent_requests OR recent>policy.max_requests_per_minute
      OR daily>policy.max_requests_per_day OR ceiling>policy.per_request_limit_microusd
      OR greatest(spent,baseline)+active*ceiling>policy.monthly_budget_microusd THEN
        RAISE EXCEPTION 'Shared provider budget or concurrency exhausted' USING ERRCODE='55000'; END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.require_model_publication(text,uuid,text) FROM PUBLIC;

CREATE FUNCTION public.lodge_model_publication(p_proof text,p_signature text,p_data text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; data jsonb; actor uuid; identity uuid; d public.model_deployments%ROWTYPE;
    v public.model_versions%ROWTYPE; m public.model_assets%ROWTYPE; eligible boolean;
    qualified jsonb;
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_proof,p_signature,'lodge-db:model-publication');
    IF proof-ARRAY['v','aud','iat','exp','nonce','actor','command','transaction','backend','data_sha256']<>'{}'::jsonb
      OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
      OR (proof->>'backend')::integer IS DISTINCT FROM pg_backend_pid()
      OR proof->>'data_sha256' IS DISTINCT FROM encode(public.digest(convert_to(p_data,'UTF8'),'sha256'),'hex')
      OR current_setting('lodge.principal_kind',true) IS DISTINCT FROM 'user'
      OR current_setting('lodge.principal_id',true) IS DISTINCT FROM proof->>'actor'
      OR nullif(current_setting('lodge.tenant_id',true),'') IS NOT NULL THEN
        RAISE EXCEPTION 'Current system publisher required' USING ERRCODE='42501'; END IF;
    actor:=(proof->>'actor')::uuid;
    IF NOT EXISTS(SELECT 1 FROM public.users WHERE id=actor AND is_active AND is_admin
        AND tenant_id IS NULL AND NOT force_password_change) THEN
        RAISE EXCEPTION 'Current system publisher required' USING ERRCODE='42501'; END IF;
    data:=p_data::jsonb; identity:=(data->>'id')::uuid;
    IF proof->>'command'='withdraw' THEN
        IF data-ARRAY['id']<>'{}'::jsonb THEN
            RAISE EXCEPTION 'Exact withdrawal required' USING ERRCODE='42501'; END IF;
        UPDATE public.platform_model_publications SET withdrawn_at=coalesce(withdrawn_at,clock_timestamp())
            WHERE id=identity;
        IF NOT FOUND THEN RAISE EXCEPTION 'Publication not found' USING ERRCODE='55000'; END IF;
        RETURN jsonb_build_object('id',identity);
    END IF;
    IF proof->>'command'<>'publish' OR data-ARRAY['id','qualification_job_id','provider_identity']<>'{}'::jsonb
      OR jsonb_typeof(data->'provider_identity') IS DISTINCT FROM 'object'
      OR data->>'qualification_job_id' IS NULL THEN
        RAISE EXCEPTION 'Completed sealed qualification required' USING ERRCODE='42501'; END IF;
    qualified:=lodge_private.model_qualification_publication((data->>'qualification_job_id')::uuid,actor);
    IF qualified IS NULL OR qualified->'provider_identity' IS DISTINCT FROM data->'provider_identity'
      OR qualified-ARRAY['specification','provider_identity','certification']<>'{}'::jsonb
      OR (qualified->'certification')-ARRAY['eligible','unavailable_reason','evidence_bundle_sha256','model_identity','calibration','precision_shortfall_accepted']<>'{}'::jsonb
      OR jsonb_typeof(qualified#>'{certification,eligible}') IS DISTINCT FROM 'boolean'
      OR jsonb_typeof(qualified#>'{certification,precision_shortfall_accepted}') IS DISTINCT FROM 'boolean' THEN
        RAISE EXCEPTION 'Exact sealed public qualification summary required' USING ERRCODE='42501'; END IF;
    data:=qualified;
    SELECT * INTO d FROM public.model_deployments
        WHERE id=(data#>>'{provider_identity,deployment_id}')::uuid FOR SHARE;
    SELECT * INTO v FROM public.model_versions WHERE id=d.model_version_id;
    SELECT * INTO m FROM public.model_assets WHERE id=d.model_id;
    IF d.id IS NULL OR d.status<>'ready' OR d.project_branch_id IS NOT NULL OR d.tenant_id IS NULL
      OR v.state<>'approved' OR v.source_kind<>'managed_import' OR v.retired_at IS NOT NULL
      OR v.model_id IS DISTINCT FROM d.model_id
      OR v.project_branch_id IS NOT NULL OR m.project_branch_id IS NOT NULL
      OR v.project_id IS DISTINCT FROM d.project_id OR v.tenant_id IS DISTINCT FROM d.tenant_id
      OR m.project_id IS DISTINCT FROM d.project_id OR m.tenant_id IS DISTINCT FROM d.tenant_id
      OR v.artifact_sha256 IS DISTINCT FROM data#>>'{specification,artifact_sha256}'
      OR (v.training_summary#>>'{managed_registration,specification}')::jsonb IS DISTINCT FROM data->'specification'
      OR m.archived_at IS NOT NULL OR m.training_spec->>'kind'<>'lodge_managed_import'
      OR d.provider_resource_id IS DISTINCT FROM data#>>'{provider_identity,resource_id}'
      OR lodge_private.model_publication_profile(d.serving_profile_id)
        IS DISTINCT FROM data#>'{provider_identity,resource_profile}'
      OR NOT EXISTS(SELECT 1 FROM public.model_releases release WHERE release.id=d.model_release_id
        AND release.model_id=d.model_id AND release.model_version_id=v.id
        AND release.project_id=d.project_id AND release.tenant_id IS NOT DISTINCT FROM d.tenant_id
        AND release.project_branch_id IS NULL AND release.channel=d.channel AND release.superseded_at IS NULL)
      OR d.provider_fqdn IS DISTINCT FROM data#>>'{provider_identity,fqdn}'
      OR d.provider_app_name IS DISTINCT FROM data#>>'{provider_identity,app_name}'
      OR d.serving_manifest_sha256 IS DISTINCT FROM data#>>'{provider_identity,serving_manifest_sha256}'
      OR d.inference_policy_id IS DISTINCT FROM (data#>>'{provider_identity,policy_id}')::uuid
      OR d.model_version_id IS DISTINCT FROM (data#>>'{provider_identity,model_version_id}')::uuid
      OR NOT EXISTS(SELECT 1 FROM lodge_private.model_serving_intents intent
        WHERE intent.subject_kind='deployment' AND intent.subject_id=d.id
          AND intent.digest=lodge_private.model_serving_subject('deployment',d.id)->>'digest')
      OR NOT EXISTS(SELECT 1 FROM lodge_private.model_snapshot_receipts receipt
        WHERE receipt.subject_kind='version' AND receipt.subject_id=v.id
          AND receipt.digest=lodge_private.model_version_digest(v.id)
          AND cardinality(receipt.input_runs)=0
          AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(receipt.sources) source
            WHERE source->>'asset_kind'<>'model' OR source->>'asset_id'<>v.model_id::text))
      OR NOT EXISTS(SELECT 1 FROM public.model_card_revisions card
        WHERE card.model_version_id=v.id AND card.review_status='approved'
          AND card.model_id=v.model_id AND card.project_branch_id IS NULL
          AND card.project_id=v.project_id AND card.tenant_id IS NOT DISTINCT FROM v.tenant_id)
      OR EXISTS(SELECT 1 FROM public.platform_model_bindings WHERE deployment_id=d.id) THEN
        RAISE EXCEPTION 'Exact original certified provider required' USING ERRCODE='42501'; END IF;
    eligible:=(data#>>'{certification,eligible}')::boolean;
    INSERT INTO public.platform_model_publications(id,name,role,state,unavailable_reason,
        specification,provider_identity,certification,digest,published_by)
    VALUES(identity,data#>>'{specification,name}',data#>>'{specification,role}',
        CASE WHEN eligible THEN 'available' ELSE 'unavailable' END,
        data#>>'{certification,unavailable_reason}',data->'specification',data->'provider_identity',
        data->'certification',encode(public.digest(convert_to(data::text,'UTF8'),'sha256'),'hex'),actor);
    RETURN jsonb_build_object('id',identity);
END
$fn$;

CREATE FUNCTION public.lodge_model_publication_available(p_id uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM public.platform_model_publications p
        JOIN public.model_deployments d ON d.id=(p.provider_identity->>'deployment_id')::uuid
        JOIN public.model_versions v ON v.id=d.model_version_id
        JOIN public.model_assets model ON model.id=d.model_id
        JOIN public.model_serving_profiles profile ON profile.id=d.serving_profile_id
        JOIN public.model_inference_policies policy ON policy.id=d.inference_policy_id
        WHERE p.id=p_id AND p.state='available' AND p.withdrawn_at IS NULL
          AND p.certification->'eligible'='true'::jsonb AND d.status='ready'
          AND d.tenant_id IS NOT NULL
          AND v.state='approved' AND v.retired_at IS NULL
          AND model.archived_at IS NULL AND profile.enabled AND policy.enabled
          AND d.project_branch_id IS NULL AND v.project_branch_id IS NULL
          AND model.project_branch_id IS NULL AND v.model_id=d.model_id
          AND v.project_id=d.project_id AND model.project_id=d.project_id
          AND v.tenant_id IS NOT DISTINCT FROM d.tenant_id
          AND model.tenant_id IS NOT DISTINCT FROM d.tenant_id
          AND profile.tenant_id IS NOT DISTINCT FROM d.tenant_id
          AND policy.tenant_id IS NOT DISTINCT FROM d.tenant_id
          AND (policy.project_id IS NULL OR policy.project_id=d.project_id)
          AND v.artifact_sha256=p.specification->>'artifact_sha256'
          AND (v.training_summary#>>'{managed_registration,specification}')::jsonb=p.specification
          AND model.training_spec->>'kind'='lodge_managed_import'
          AND model.release_policy->(p.role)->'enabled'='true'::jsonb
          AND model.release_policy->(p.role)->>'served_model_id'=p.specification->>'served_model_id'
          AND policy.allowed_profile_ids ? profile.id::text AND policy.allowed_regions ? d.region
          AND d.model_version_id=(p.provider_identity->>'model_version_id')::uuid
          AND d.provider_fqdn=p.provider_identity->>'fqdn'
          AND d.serving_manifest_sha256=p.provider_identity->>'serving_manifest_sha256'
          AND d.provider_resource_id=p.provider_identity->>'resource_id'
          AND lodge_private.model_publication_profile(d.serving_profile_id)=p.provider_identity->'resource_profile'
          AND EXISTS(SELECT 1 FROM public.model_releases release WHERE release.id=d.model_release_id
            AND release.superseded_at IS NULL AND release.model_version_id=v.id
            AND release.model_id=d.model_id AND release.channel=d.channel
            AND release.project_id=d.project_id AND release.tenant_id IS NOT DISTINCT FROM d.tenant_id
            AND release.project_branch_id IS NULL)
          AND EXISTS(SELECT 1 FROM public.model_card_revisions card WHERE card.model_version_id=v.id
            AND card.model_id=model.id AND card.project_id=d.project_id
            AND card.tenant_id IS NOT DISTINCT FROM d.tenant_id AND card.project_branch_id IS NULL
            AND card.review_status='approved')
          AND EXISTS(SELECT 1 FROM lodge_private.model_serving_intents intent
            WHERE intent.subject_kind='deployment' AND intent.subject_id=d.id
              AND intent.digest=lodge_private.model_serving_subject('deployment',d.id)->>'digest')
          AND EXISTS(SELECT 1 FROM lodge_private.model_snapshot_receipts receipt
            WHERE receipt.subject_kind='version' AND receipt.subject_id=v.id
              AND receipt.digest=lodge_private.model_version_digest(v.id)))
$fn$;
REVOKE ALL ON FUNCTION public.lodge_model_publication(text,text,text) FROM PUBLIC;
DO $grant$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_model_publication(text,text,text) TO lodge_app;
    END IF;
END
$grant$;
