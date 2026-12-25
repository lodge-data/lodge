# ruff: noqa: E501
"""Permit system operators to publish M1/M3 without a certification job."""

from alembic import op
from sqlalchemy import text

revision = "0836_std_model_operator"
down_revision = "0835"
branch_labels = None
depends_on = None
requires_runtime_convergence = True

_OLD = """    IF proof->>'command'<>'publish' OR data-ARRAY['id','qualification_job_id','provider_identity']<>'{}'::jsonb
      OR jsonb_typeof(data->'provider_identity') IS DISTINCT FROM 'object'
      OR data->>'qualification_job_id' IS NULL THEN
        RAISE EXCEPTION 'Completed sealed qualification required' USING ERRCODE='42501'; END IF;
    qualified:=lodge_private.model_qualification_publication((data->>'qualification_job_id')::uuid,actor);
    IF qualified IS NULL OR qualified->'provider_identity' IS DISTINCT FROM data->'provider_identity'
      OR qualified-ARRAY['specification','provider_identity','certification']<>'{}'::jsonb
      OR (qualified->'certification')-ARRAY['eligible','unavailable_reason','evidence_bundle_sha256','model_identity','calibration','precision_shortfall_accepted','m1_quality_accepted']<>'{}'::jsonb
      OR jsonb_typeof(qualified#>'{certification,eligible}') IS DISTINCT FROM 'boolean'
      OR jsonb_typeof(qualified#>'{certification,precision_shortfall_accepted}') IS DISTINCT FROM 'boolean' THEN
        RAISE EXCEPTION 'Exact sealed public qualification summary required' USING ERRCODE='42501'; END IF;
"""
_NEW = """    IF proof->>'command'='publish_standard' THEN
        IF data-ARRAY['id','provider_identity','specification','model_identity','calibration']<>'{}'::jsonb
          OR jsonb_typeof(data->'provider_identity') IS DISTINCT FROM 'object'
          OR jsonb_typeof(data->'specification') IS DISTINCT FROM 'object'
          OR jsonb_typeof(data->'model_identity') IS DISTINCT FROM 'object'
          OR (data->'model_identity')-ARRAY['manifest_sha256','environment_lock_sha256']<>'{}'::jsonb
          OR coalesce(data#>>'{model_identity,manifest_sha256}','') !~ '^[0-9a-f]{64}$'
          OR coalesce(data#>>'{model_identity,environment_lock_sha256}','') !~ '^[0-9a-f]{64}$'
          OR NOT EXISTS (SELECT 1 FROM public.model_versions original
              WHERE original.id=(data#>>'{provider_identity,model_version_id}')::uuid
                AND original.manifest_sha256=data#>>'{model_identity,manifest_sha256}'
                AND original.environment_lock_sha256=data#>>'{model_identity,environment_lock_sha256}')
          OR coalesce(data#>>'{specification,role}','') NOT IN ('entity_extractor','resolution_scorer')
          OR (data#>>'{specification,role}'='resolution_scorer'
              AND (jsonb_typeof(data->'calibration') IS DISTINCT FROM 'object'
                   OR data#>>'{calibration,source_sha256}' IS DISTINCT FROM
                      data#>>'{specification,runtime_identity_sha256}'))
          OR (data#>>'{specification,role}'='entity_extractor' AND data ? 'calibration') THEN
            RAISE EXCEPTION 'Exact operator-approved standard model required' USING ERRCODE='42501';
        END IF;
        qualified:=jsonb_build_object(
            'specification',data->'specification',
            'provider_identity',data->'provider_identity',
            'certification',jsonb_build_object('eligible',true,'unavailable_reason',NULL,
                'operator_approved',true,'model_identity',data->'model_identity') || CASE
                WHEN data#>>'{specification,role}'='resolution_scorer'
                THEN jsonb_build_object('calibration',data->'calibration')
                ELSE '{}'::jsonb END);
    ELSE
        IF proof->>'command'<>'publish' OR data-ARRAY['id','qualification_job_id','provider_identity']<>'{}'::jsonb
          OR jsonb_typeof(data->'provider_identity') IS DISTINCT FROM 'object'
          OR data->>'qualification_job_id' IS NULL THEN
            RAISE EXCEPTION 'Completed sealed qualification required' USING ERRCODE='42501'; END IF;
        qualified:=lodge_private.model_qualification_publication((data->>'qualification_job_id')::uuid,actor);
        IF qualified IS NULL OR qualified->'provider_identity' IS DISTINCT FROM data->'provider_identity'
          OR qualified-ARRAY['specification','provider_identity','certification']<>'{}'::jsonb
          OR (qualified->'certification')-ARRAY['eligible','unavailable_reason','evidence_bundle_sha256','model_identity','calibration','precision_shortfall_accepted','m1_quality_accepted']<>'{}'::jsonb
          OR jsonb_typeof(qualified#>'{certification,eligible}') IS DISTINCT FROM 'boolean'
          OR jsonb_typeof(qualified#>'{certification,precision_shortfall_accepted}') IS DISTINCT FROM 'boolean' THEN
            RAISE EXCEPTION 'Exact sealed public qualification summary required' USING ERRCODE='42501'; END IF;
    END IF;
"""


def _replace(source: str, target: str) -> None:
    definition = op.get_bind().scalar(
        text(
            "SELECT pg_get_functiondef('public.lodge_model_publication(text,text,text)'::regprocedure)"
        )
    )
    if definition is None or definition.count(source) != 1:
        raise RuntimeError("Publication receiver changed; refusing an unsafe migration")
    op.execute(definition.replace(source, target, 1))


def upgrade() -> None:
    _replace(_OLD, _NEW)


def downgrade() -> None:
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM platform_model_publications "
            "WHERE certification->'operator_approved'='true'::jsonb)"
        )
    ):
        raise RuntimeError("Remove operator-approved publications before downgrading")
    _replace(_NEW, _OLD)
