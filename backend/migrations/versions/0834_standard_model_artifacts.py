"""Authorize runner access to exactly the files of a published standard model."""

from alembic import op

revision = "0834_standard_model_artifacts"
down_revision = "0833_m1_models"
branch_labels = None
depends_on = None
requires_runtime_convergence = True


def upgrade() -> None:
    op.execute(
        r"""
        CREATE FUNCTION public.lodge_standard_model_artifact(p_proof text, p_signature text)
        RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
        DECLARE
            proof jsonb;
            publication public.platform_model_publications%ROWTYPE;
            deployment public.model_deployments%ROWTYPE;
            artifact jsonb;
            relative_path text;
            prefix text;
        BEGIN
            proof:=lodge_private.verify_auth_assertion(
                p_proof,p_signature,'lodge-db:standard-model-artifact');
            IF proof->>'backend' IS DISTINCT FROM pg_backend_pid()::text
              OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
              OR NOT EXISTS (SELECT 1 FROM public.model_compute_runners r
                WHERE r.id=(proof->>'runner_id')::uuid AND r.enabled
                  AND r.tenant_id IS NOT NULL
                  AND r.tenant_id=(proof->>'tenant_id')::uuid
                  AND r.token_hash=proof->>'token_hash') THEN
                RAISE EXCEPTION 'An enabled tenant runner is required' USING ERRCODE='42501';
            END IF;
            SELECT * INTO publication FROM public.platform_model_publications
              WHERE id=(proof->>'publication_id')::uuid
                AND role IN ('entity_extractor','resolution_scorer');
            IF NOT FOUND OR NOT public.lodge_model_publication_available(publication.id) THEN
                RAISE EXCEPTION 'Standard model unavailable' USING ERRCODE='42501';
            END IF;
            relative_path:=proof->>'path';
            IF relative_path IS NULL OR relative_path='' OR relative_path LIKE '/%'
              OR relative_path ~ '(^|/)\.\.(/|$)' OR position(E'\\' in relative_path)>0
              OR jsonb_typeof(publication.specification#>'{manifest,files}')<>'array' THEN
                RAISE EXCEPTION 'Invalid artifact path' USING ERRCODE='42501';
            END IF;
            SELECT min(value::text)::jsonb INTO artifact
              FROM jsonb_array_elements(publication.specification#>'{manifest,files}')
              WHERE value->>'path'=relative_path HAVING count(*)=1;
            IF artifact IS NULL OR artifact->>'sha256' !~ '^[0-9a-f]{64}$'
              OR (artifact->>'size_bytes')::bigint < 1 THEN
                RAISE EXCEPTION 'Artifact unavailable' USING ERRCODE='42501';
            END IF;
            SELECT * INTO deployment FROM public.model_deployments
              WHERE id=(publication.provider_identity->>'deployment_id')::uuid;
            prefix:=regexp_replace(publication.specification->>'artifact_key','/[^/]+$','');
            IF deployment.tenant_id IS NULL OR deployment.project_id IS NULL
              OR prefix IS NULL OR prefix=''
              OR prefix=publication.specification->>'artifact_key' THEN
                RAISE EXCEPTION 'Artifact source unavailable' USING ERRCODE='42501';
            END IF;
            RETURN jsonb_build_object('tenant_id',deployment.tenant_id,
                'project_id',deployment.project_id,'key',prefix||'/'||relative_path,
                'sha256',artifact->>'sha256',
                'size_bytes',(artifact->>'size_bytes')::bigint,'publication_digest',publication.digest);
        END
        $fn$;
        REVOKE ALL ON FUNCTION public.lodge_standard_model_artifact(text,text) FROM PUBLIC;
        DO $grant$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION public.lodge_standard_model_artifact(text,text)
                  TO lodge_app;
            END IF;
        END $grant$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_standard_model_artifact(text,text)")
