"""Retire old enforcement storage only after exact private source preservation."""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0709"
down_revision = "0747"
branch_labels = None
depends_on = None
requires_runtime_convergence = True

_TABLES = (
    "subject_assignments",
    "subject_identity_rules",
    "subject_reconciliation_runs",
    "subject_scope_policies",
    "principal_subject_bindings",
    "access_marking_assignments",
    "access_marking_authorities",
    "access_marking_eligibilities",
    "access_markings",
    "asset_audience_grants",
    "asset_audience_policies",
)
_INDEXES = (
    "ix_entities_policy_carrying",
    "ix_entities_policy_carrier_project",
    "ix_entities_policy_key_stats",
)
_FUNCTIONS = (
    "public.insert_identifier_claim_subject_assignments()",
    "public.invalidate_changed_entity_subject_assignments()",
    "public.lodge_main_adopt_subject_assignments()",
    "public.lodge_rcv_access_marking_assignments()",
    "public.lodge_rcv_subject_scope_policies()",
    "public.rebuild_identifier_claim_subject_assignments(uuid,uuid,uuid,uuid,text)",
    "public.sync_identifier_claim_subject_assignments()",
    "lodge_private.assert_legacy_marking_sources_ready()",
)


def upgrade() -> None:
    # This preflight is read-only and works after a partially completed retry.
    # Every surviving old row must still match its immutable original exactly.
    source = Path(__file__).parents[1] / "sql" / "0709_retire_legacy_access.sql"
    op.execute(source.read_text())
    definition = op.get_bind().scalar(
        text(
            "SELECT pg_get_functiondef("
            "'lodge_private.access_evaluation_contexts(uuid,text,uuid)'::regprocedure)"
        )
    )
    op.execute(definition.replace("'subject_assignments',", ""))
    execute_with_lock_retries(
        op,
        [f"DROP INDEX IF EXISTS public.{name}" for name in _INDEXES]
        + [f"DROP FUNCTION IF EXISTS {signature} CASCADE" for signature in _FUNCTIONS[:-1]]
        + [f"DROP TABLE IF EXISTS public.{table} CASCADE" for table in _TABLES]
        + [
            f"DROP FUNCTION IF EXISTS {_FUNCTIONS[-1]}",
            "DROP TRIGGER IF EXISTS stamp_relationship_policy_flag ON public.entity_relationships",
            "ALTER TABLE public.entity_relationships "
            "DROP COLUMN IF EXISTS has_policy_carrier CASCADE",
            "DROP FUNCTION IF EXISTS public.stamp_relationship_policy_flag()",
        ],
    )


def downgrade() -> None:
    raise RuntimeError("Retired access decisions remain in immutable private evidence")
