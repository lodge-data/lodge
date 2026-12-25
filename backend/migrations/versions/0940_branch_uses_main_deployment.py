"""A project branch may infer against a Main model deployment it inherits.

Branches read every Main asset they have not replaced, but the serving receiver
required the deployment, the request and the model version to carry the
caller's exact branch label. A branch contract that selected a Main-owned
managed M3 deployment therefore could not be saved (a large internal-ops project,
Dec 2 2026), and a branch run could never have scored with it.

The signed serving proof now carries the caller's branch. The receiver accepts
it for a Main deployment only to check it (``require``), and only when the
branch is active in the deployment's project and tenant and has not taken a
branch copy of the deployment's model. An inference request made that way is
the branch's own row: it is registered, captured and completed in the branch,
and its model version must belong to its deployment's owner. Every other
command (register, actor, complete, protect, capture_use) stays exact-scope,
so Main and other branches cannot read the branch's request and a branch still
cannot use another branch's deployment.

Client idempotency keys move into the request's own scope, so a branch and Main
(or two branches) using one deployment never replay or collide with each
other's requests.

Revision ID: 0940_branch_uses_main_deployment
Revises: 0939_export_and_outbox_due
"""

from alembic import op
from sqlalchemy import text

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries
from backend.migrations.tenant_access_patches import Edit, apply

revision = "0940_branch_uses_main_deployment"
down_revision = "0939_export_and_outbox_due"
branch_labels = None
depends_on = None

_SIGNATURE = "public.lodge_model_serving_intent(text,text,text)"
_INHERITS_NAME = "lodge_private.model_serving_branch_inherits"
_INHERITS = f"{_INHERITS_NAME}(uuid,uuid,uuid,uuid)"
_TABLE = "model_inference_requests"
_CONSTRAINT = "uq_model_inference_request_idempotency"
_SCOPED_INDEX = "uq_model_inference_request_idempotency_scope"
_UNSCOPED_INDEX = "uq_model_inference_request_idempotency_unscoped"

_INHERITS_DEFINITION = f"""
CREATE OR REPLACE FUNCTION {_INHERITS_NAME}(
    p_project uuid,p_tenant uuid,p_branch uuid,p_model uuid)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT p_branch IS NOT NULL
      AND EXISTS(SELECT 1 FROM public.project_branches b WHERE b.id=p_branch
          AND b.project_id=p_project AND b.tenant_id IS NOT DISTINCT FROM p_tenant
          AND b.status='active' AND b.archived_at IS NULL)
      AND NOT EXISTS(SELECT 1 FROM public.project_branch_changes c
          WHERE c.branch_id=p_branch AND c.resource_kind='model'
            AND c.logical_resource_id=p_model)
$fn$;
REVOKE ALL ON FUNCTION {_INHERITS} FROM PUBLIC;
"""

_DECLARE = "    inference public.model_inference_requests%ROWTYPE; use_state jsonb;\n"
_DECLARE_OWNER = _DECLARE.replace("use_state jsonb;", "use_state jsonb; serving_owner uuid;")
_SCOPE = (
    "    IF tenant IS DISTINCT FROM (proof->>'tenant')::uuid\n"
    "      OR branch IS DISTINCT FROM (proof->>'branch')::uuid THEN\n"
    "        RAISE EXCEPTION 'Serving intent scope changed' USING ERRCODE='42501'; END IF;\n"
)
_SCOPE_INHERITED = (
    "    IF tenant IS DISTINCT FROM (proof->>'tenant')::uuid\n"
    "      OR (branch IS DISTINCT FROM (proof->>'branch')::uuid AND NOT (\n"
    "        kind='deployment' AND command='require' AND "
    + main_owned_sql(None, table="model_deployments", column="branch")
    + f"\n        AND {_INHERITS_NAME}(project,tenant,\n"
    "            (proof->>'branch')::uuid,(body->>'model')::uuid))) THEN\n"
    "        RAISE EXCEPTION 'Serving intent scope changed' USING ERRCODE='42501'; END IF;\n"
)
_VERSION = (
    "        SELECT * INTO version_saved FROM lodge_private.model_snapshot_receipts\n"
    "            WHERE subject_kind='version' AND subject_id=(body->>'version')::uuid;\n"
    "        IF version_saved.captured_at IS NULL OR version_saved.project_id<>project\n"
    "          OR version_saved.tenant_id IS DISTINCT FROM tenant\n"
    "          OR version_saved.branch_id IS DISTINCT FROM branch\n"
)
_VERSION_OF_OWNER = (
    "        serving_owner:=branch;\n"
    "        IF kind='inference' THEN\n"
    "            SELECT used.project_branch_id INTO serving_owner\n"
    "                FROM public.model_deployments used\n"
    "                WHERE used.id=(body->>'deployment')::uuid AND used.project_id=project\n"
    "                  AND used.tenant_id IS NOT DISTINCT FROM tenant\n"
    "                  AND used.model_id=(body->>'model')::uuid\n"
    "                  AND used.model_version_id=(body->>'version')::uuid\n"
    "                  AND (used.project_branch_id IS NOT DISTINCT FROM branch OR ("
    + main_owned_sql("used", table="model_deployments")
    + f"\n                    AND {_INHERITS_NAME}(project,tenant,branch,used.model_id)));\n"
    "            IF NOT FOUND THEN\n"
    "                RAISE EXCEPTION 'Inference deployment is outside this scope'"
    " USING ERRCODE='42501'; END IF;\n"
    "        END IF;\n"
    + _VERSION.replace("IS DISTINCT FROM branch\n", "IS DISTINCT FROM serving_owner\n")
)
_EDITS = ((_DECLARE, _DECLARE_OWNER), (_SCOPE, _SCOPE_INHERITED), (_VERSION, _VERSION_OF_OWNER))


def _replace_receiver(edits: tuple[tuple[str, str], ...]) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    patched = apply(_SIGNATURE, definition, tuple(Edit(old, new) for old, new in edits))
    execute_with_lock_retries(
        op,
        ["SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s';\n" + patched],
        attempts=40,
    )


def _scoped_key_installed() -> bool:
    return bool(
        op.get_bind().scalar(
            text(
                "SELECT pg_get_constraintdef(oid) LIKE '%project_branch_id%' FROM pg_constraint "
                "WHERE conrelid=CAST(:table AS regclass) AND conname=:name"
            ),
            {"table": _TABLE, "name": _CONSTRAINT},
        )
    )


def upgrade() -> None:
    if not _scoped_key_installed():
        ensure_index_concurrently(
            op,
            index_name=_SCOPED_INDEX,
            table_name=_TABLE,
            columns=["deployment_id", "project_branch_id", "idempotency_key"],
            expected_fragments=(
                "unique",
                "(deployment_id, project_branch_id, idempotency_key)",
                "nulls not distinct",
            ),
            unique=True,
            nulls_not_distinct=True,
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        )
        execute_with_lock_retries(
            op,
            [
                f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_CONSTRAINT}, "
                f"ADD CONSTRAINT {_CONSTRAINT} UNIQUE USING INDEX {_SCOPED_INDEX}"
            ],
        )
    execute_with_lock_retries(op, [_INHERITS_DEFINITION])
    _replace_receiver(_EDITS)


def downgrade() -> None:
    # A branch's request against a Main deployment cannot be re-scoped to Main
    # without writing branch data onto Main; keep the receiver that reads it.
    if op.get_bind().scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM model_inference_requests r "
            "JOIN model_deployments d ON d.id=r.deployment_id "
            "WHERE r.project_branch_id IS DISTINCT FROM d.project_branch_id)"
        )
    ):
        raise RuntimeError("Retain branch serving while branch requests use Main deployments")
    _replace_receiver(tuple((new, old) for old, new in reversed(_EDITS)))
    execute_with_lock_retries(op, [f"DROP FUNCTION IF EXISTS {_INHERITS}"])
    ensure_index_concurrently(
        op,
        index_name=_UNSCOPED_INDEX,
        table_name=_TABLE,
        columns=["deployment_id", "idempotency_key"],
        expected_fragments=("unique", "(deployment_id, idempotency_key)"),
        unique=True,
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )
    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_CONSTRAINT}, "
            f"ADD CONSTRAINT {_CONSTRAINT} UNIQUE USING INDEX {_UNSCOPED_INDEX}"
        ],
    )
