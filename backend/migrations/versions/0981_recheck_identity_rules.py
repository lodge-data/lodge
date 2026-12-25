"""Recheck records a rule keys by the record itself.

Before a branch's working copy was named by the record it copies, a rule such as
"an athlete's managers" keyed the copy by its own row id. The requirement stored
for Main's record combines Main with every open branch, so it asked for a second
key nobody holds, and stayed that way after the evaluation was corrected.

Each enabled classification rule that reads a record's identity is applied once
more, in projects that have branches. Nothing about a rule or an approval
changes: a record keeps its stored requirement until its recheck replaces it.

Revision ID: 0981_recheck_identity_rules
Revises: 0980_main_relabel_keeps_access
"""

from __future__ import annotations

from alembic import op

revision = "0981_recheck_identity_rules"
down_revision = "0980_main_relabel_keeps_access"
branch_labels = None
depends_on = None

_REAPPLY = """
INSERT INTO public.access_work(tenant_id,project_id,kind,rule_id,payload)
SELECT r.tenant_id,r.project_id,'rule_apply',r.id,jsonb_build_object('rule_kind',r.kind)
FROM public.access_rules r
WHERE r.enabled AND r.kind='classification'
  AND jsonb_path_exists(r.definition,'$.**.source ? (@ == "record_id")')
  AND EXISTS(SELECT 1 FROM public.project_branches b WHERE b.project_id=r.project_id)
  AND NOT EXISTS(SELECT 1 FROM public.access_work w WHERE w.rule_id=r.id
    AND w.kind='rule_apply' AND w.status='queued')
"""


def upgrade() -> None:
    op.execute(_REAPPLY)


def downgrade() -> None:
    """The recheck only recomputed requirements; there is nothing to undo."""
