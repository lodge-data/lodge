"""Let Main compaction relabel records that access rules read.

Compaction drops the label of a branch that already joined Main. The label is
part of what an approval of a rule's input covers, so in a project with a rule
that reads related records the guard refused every batch, and compaction of the
branch failed on each attempt.

An update that only drops the label of a joined branch is no longer an input
change (``lodge_private.is_main_relabel``):

- the guard admits it and moves each approval that still matched the record to
  the record's new label, so nobody has to confirm it again. An approval that no
  longer matched stays unmatched;
- deleting the branch's own change list afterwards is admitted for records that no
  longer carry its label;
- the triggers that hold a changed record and queue its rules again skip it, so
  no record is hidden while a branch is compacted.

Every other update is checked as before.

Revision ID: 0980_main_relabel_keeps_access
Revises: 0979_related_page_fence_policy
"""

from __future__ import annotations

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0980_main_relabel_keeps_access"
down_revision = "0979_related_page_fence_policy"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"

_COMPACTING = "current_setting('lodge.main_compaction', true) = 'on'"

_GUARD = "lodge_private.guard_grant_input_statement()"
_GUARD_ANCHOR = """BEGIN
    IF TG_OP='UPDATE' THEN
        changes_sql := 'SELECT to_jsonb(o) AS before,"""
# The marker only saves ordinary updates the comparison. Every row must pair
# with its old self and pass, or the whole statement is checked as before.
_GUARD_RELABEL = f"""BEGIN
    IF TG_OP='UPDATE' AND root_kind<>'property_value' AND {_COMPACTING} THEN
        EXECUTE format($relabel$
            SELECT count(*)=(SELECT count(*) FROM lodge_new_inputs)
                AND bool_and(lodge_private.is_main_relabel(to_jsonb(o),to_jsonb(n)))
            FROM lodge_old_inputs o JOIN lodge_new_inputs n USING (%I)
        $relabel$,CASE root_kind WHEN 'bundled_relationship' THEN 'bundle_id' ELSE 'id' END)
            INTO relabel;
        IF relabel THEN
            SELECT array_agg(DISTINCT m.project_id ORDER BY m.project_id) INTO projects
            FROM lodge_old_inputs o
            JOIN public.project_main_members m ON m.branch_id=o.project_branch_id
            WHERE EXISTS(SELECT 1 FROM public.access_input_approvals a
                WHERE a.project_id=m.project_id);
            -- A rule pass reads a record and its approval in two statements under
            -- this lock; it must not see the label change between them.
            FOREACH project IN ARRAY coalesce(projects,'{{}}'::uuid[]) LOOP
                IF NOT lodge_private.shares_access_inputs(project) THEN
                    PERFORM pg_advisory_xact_lock(hashtextextended(project::text,1963));
                END IF;
            END LOOP;
            EXECUTE format($carry$
                WITH versions AS MATERIALIZED (
                    SELECT DISTINCT a.rule_id,a.rule_version FROM public.access_input_approvals a
                    WHERE a.project_id=ANY($1)
                ), changed AS MATERIALIZED (%s), carried AS MATERIALIZED (
                    SELECT e.rule_id,e.rule_version,e.target_id,a.rule_definition,
                        lodge_private.grant_input_semantic($2,c.before)||x.extra AS before,
                        lodge_private.grant_input_semantic($2,c.after)||x.extra AS after
                    FROM changed c CROSS JOIN versions v
                    JOIN lodge_private.access_input_evidence e ON e.rule_id=v.rule_id
                        AND e.rule_version=v.rule_version AND e.target_kind=$2 AND e.target_id=c.id
                    JOIN public.access_input_approvals a ON a.id=e.approval_id
                    -- A lineage edge is confirmed as an input of one project.
                    CROSS JOIN LATERAL (SELECT CASE WHEN $2='asset_edge'
                        THEN jsonb_build_object('project_id',e.project_id)
                        ELSE '{{}}'::jsonb END AS extra) x
                )
                UPDATE lodge_private.access_input_evidence e
                SET semantic_digest=lodge_private.access_input_digest(c.rule_definition,$2,c.after)
                FROM carried c
                WHERE e.rule_id=c.rule_id AND e.rule_version=c.rule_version
                  AND e.target_kind=$2 AND e.target_id=c.target_id
                  AND e.semantic_digest=
                      lodge_private.access_input_digest(c.rule_definition,$2,c.before)
            $carry$,CASE root_kind WHEN 'bundled_relationship' THEN format(
                'SELECT o.id,o.row AS before,n.row AS after FROM (%s) o JOIN (%s) n USING (id)',
                lodge_private.bundled_input_rows_sql('lodge_old_inputs'),
                lodge_private.bundled_input_rows_sql('lodge_new_inputs'))
                ELSE 'SELECT id,to_jsonb(o) AS before,to_jsonb(n) AS after
                    FROM lodge_old_inputs o JOIN lodge_new_inputs n USING (id)' END)
                USING projects,input_kind;
            RETURN NULL;
        END IF;
    END IF;
    IF TG_OP='UPDATE' THEN
        changes_sql := 'SELECT to_jsonb(o) AS before,"""

_EDITS: tuple[tuple[str, tuple[Edit, ...]], ...] = (
    (
        _GUARD,
        (
            Edit(
                "    rule_changed boolean;\nBEGIN",
                "    rule_changed boolean;\n    relabel boolean;\nBEGIN",
            ),
            Edit(_GUARD_ANCHOR, _GUARD_RELABEL),
        ),
    ),
    (
        "lodge_private.guard_branch_access_input()",
        (
            Edit(
                "source_table text; new_fork boolean;",
                "source_table text; new_fork boolean; settled boolean;",
            ),
            Edit(
                "input.value->>'resource_kind') THEN CONTINUE; END IF;\n",
                "input.value->>'resource_kind') THEN CONTINUE; END IF;\n"
                "        -- Compaction deletes the change list of a branch that joined Main. Only\n"
                "        -- an open branch's list decides what a rule reads, so an entry whose\n"
                "        -- record no longer carries the branch label changes nothing.\n"
                "        IF TG_OP='DELETE' AND EXISTS(SELECT 1 FROM public.project_main_members m\n"
                "            WHERE m.branch_id=OLD.branch_id AND m.state='member') THEN\n"
                "            EXECUTE format('SELECT NOT EXISTS(SELECT 1 FROM public.%I r '\n"
                "                ||'WHERE r.id=$1 AND to_jsonb(r)->>''project_branch_id''=$2)',\n"
                "                source_table)\n"
                "                INTO settled USING OLD.resource_id,OLD.branch_id::text;\n"
                "            IF settled THEN CONTINUE; END IF;\n"
                "        END IF;\n",
            ),
        ),
    ),
    (
        "lodge_private.on_record_update()",
        (
            Edit(
                "BEGIN\n    IF NEW.project_id IS NULL",
                f"BEGIN\n    IF {_COMPACTING}\n"
                "       AND lodge_private.is_main_relabel(old_row, new_row) THEN\n"
                "        RETURN NULL;\n    END IF;\n    IF NEW.project_id IS NULL",
            ),
        ),
    ),
    (
        "lodge_private.on_bundle_relationship_change()",
        (
            Edit(
                "BEGIN\n    IF TG_OP = 'INSERT' THEN",
                # Nested: Postgres plans a whole condition, and a DELETE has no new rows.
                f"BEGIN\n    IF TG_OP = 'UPDATE' AND {_COMPACTING} THEN\n"
                "        IF NOT EXISTS (\n"
                "            SELECT 1 FROM lodge_new_bundle_rows n\n"
                "            LEFT JOIN lodge_old_bundle_rows o USING (bundle_id)\n"
                "            WHERE NOT lodge_private.is_main_relabel(to_jsonb(o), to_jsonb(n))\n"
                "        ) THEN\n            RETURN NULL;\n        END IF;\n    END IF;\n"
                "    IF TG_OP = 'INSERT' THEN",
            ),
        ),
    ),
)


def _patch(signature: str, edits: tuple[Edit, ...]) -> None:
    """Edit the live definition, so earlier patches to the same function are kept."""
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": signature}
    )
    op.execute(apply(signature, definition, edits))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0980_main_relabel_keeps_access.sql").read_text())
    for signature, edits in _EDITS:
        _patch(signature, edits)


def downgrade() -> None:
    for signature, edits in _EDITS:
        _patch(signature, tuple(Edit(edit.new, edit.old) for edit in reversed(edits)))
    op.execute("DROP FUNCTION lodge_private.is_main_relabel(jsonb,jsonb)")
