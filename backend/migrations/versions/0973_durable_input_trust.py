"""Keep a sheet confirmed through changes that do not change what it writes.

A confirmation of a sheet compared the whole mapping row, so a column added
upstream, a paused refresh or a renamed mapping ended it, and saving a rule,
even to rename it, ended every confirmation of what the rule reads. Someone
then had to notice and confirm the same sheet again while its refreshes were
refused.

The comparison now covers the table and how its rows become records, and a
rule's new version can take over the confirmations of an earlier version that
reads the same content (``lodge_carry_access_input_approvals``).

Sheets whose confirmation only the old comparison had ended count again with
this revision, so their refused refreshes are released and the rules reading
them are applied once more. One that lapsed before somebody withdrew the sheet
is withdrawn with it first: withdrawing used to end only the newest.

Revision ID: 0973_durable_input_trust
Revises: 0972_property_value_changed_at
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0973_durable_input_trust"
down_revision = "0972_property_value_changed_at"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"

_INPUT_CHANGE = "lodge_private.on_principal_input_change()"
_WHOLE_ROW = "ELSE (to_jsonb(NEW) - 'updated_at') IS DISTINCT FROM (to_jsonb(OLD) - 'updated_at')"
_INPUT_ONLY = (
    "ELSE public.lodge_mapping_input(to_jsonb(NEW)) "
    "IS DISTINCT FROM public.lodge_mapping_input(to_jsonb(OLD))"
)

# Lapsed confirmations of a sheet a person withdrew afterwards. None counts today,
# so nothing loses access and the triggers that withdraw grants must not run.
_WITHDRAW_LAPSED = (
    "ALTER TABLE public.access_input_approvals DISABLE TRIGGER USER",
    """
UPDATE public.access_input_approvals a SET revoked_at=now()
FROM public.tabular_ontology_mappings m
WHERE m.id=a.mapping_id AND a.source_kind='mapping' AND a.revoked_at IS NULL
    AND (a.source_snapshot->'mapping') - ARRAY['source_writeback','updated_at']
        IS DISTINCT FROM to_jsonb(m) - ARRAY['source_writeback','updated_at']
    AND EXISTS(SELECT 1 FROM public.access_input_approvals w WHERE w.project_id=a.project_id
        AND w.rule_id=a.rule_id AND w.rule_version=a.rule_version AND w.mapping_id=a.mapping_id
        AND w.revoked_at>=a.created_at)
""",
    "ALTER TABLE public.access_input_approvals ENABLE TRIGGER USER",
)

# Confirmations that count under the new comparison and did not under the old.
_RESTORED = """
CREATE TEMP TABLE restored_input_trust ON COMMIT DROP AS
SELECT DISTINCT r.tenant_id,r.project_id,r.id AS rule_id,r.kind AS rule_kind,m.id AS mapping_id
FROM public.access_input_approvals a
JOIN public.access_rules r ON r.id=a.rule_id AND r.enabled
    AND r.version=a.rule_version AND r.definition=a.rule_definition
JOIN public.tabular_ontology_mappings m ON m.id=a.mapping_id
    AND m.project_id=a.project_id AND m.status='active'
WHERE a.source_kind='mapping' AND a.completed_at IS NOT NULL AND a.revoked_at IS NULL
    AND lodge_private.mapping_branch_open(a.project_id,m.project_branch_id)
    AND public.lodge_mapping_input(a.source_snapshot->'mapping')
        =public.lodge_mapping_input(to_jsonb(m))
    AND (a.source_snapshot->'mapping') - ARRAY['source_writeback','updated_at']
        IS DISTINCT FROM to_jsonb(m) - ARRAY['source_writeback','updated_at']
"""

# As release_unapproved_input_hold does when an approval completes.
_RELEASE_REFUSED = """
UPDATE public.tabular_ontology_materialization_runs run
SET execution_options=(run.execution_options-'deterministic_failure')
    ||jsonb_build_object('input_approved_at',now())
WHERE run.mapping_id IN (SELECT mapping_id FROM restored_input_trust)
    AND run.status='failed'
    AND run.execution_options->'deterministic_failure'->>'kind'='unapproved_access_input'
"""

_REAPPLY = """
INSERT INTO public.access_work(tenant_id,project_id,kind,rule_id,payload)
SELECT DISTINCT t.tenant_id,t.project_id,'rule_apply',t.rule_id,
    jsonb_build_object('rule_kind',t.rule_kind)
FROM restored_input_trust t
WHERE NOT EXISTS(SELECT 1 FROM public.access_work w WHERE w.project_id=t.project_id
    AND w.rule_id=t.rule_id AND w.kind='rule_apply' AND w.status='queued')
"""


def _replace_once(function: str, before: str, after: str) -> None:
    """Patch the live definition, so earlier patches to the same function are kept."""
    op.execute(
        f"""
        DO $patch$
        DECLARE definition text:=pg_get_functiondef('{function}'::regprocedure);
        BEGIN
            IF (length(definition)-length(replace(definition,$before${before}$before$,'')))
                    <> length($before${before}$before$) THEN
                RAISE EXCEPTION 'Canonical definition of {function} changed';
            END IF;
            EXECUTE replace(definition,$before${before}$before$,$after${after}$after$);
        END
        $patch$;
        """
    )


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0973_durable_input_trust.sql").read_text())
    _replace_once(_INPUT_CHANGE, _WHOLE_ROW, _INPUT_ONLY)
    for statement in (*_WITHDRAW_LAPSED, _RESTORED, _RELEASE_REFUSED, _REAPPLY):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP FUNCTION public.lodge_carry_access_input_approvals(uuid,uuid,integer,uuid[])")
    _replace_once(_INPUT_CHANGE, _INPUT_ONLY, _WHOLE_ROW)
    op.execute((_SQL / "0973_durable_input_trust_down.sql").read_text())
