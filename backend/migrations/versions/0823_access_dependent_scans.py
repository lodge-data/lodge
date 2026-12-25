"""Hold the records a data change reaches instead of hiding the whole project.

A write to a record that a related classification rule reads (an access tier
whose keys an athlete's requirement comes from, say) reset the rule's
``applied_version``. The refresh barrier then hid every record in the project
until the rule had been applied to all of them again, which takes many
minutes on a large project.

The write now records a dependent scan naming the records it changed. While a
scan is open the rule counts as applying, exactly as before, so nothing reads a
stale requirement. The governance worker takes the scan within a minute, holds
the records within the rule's reach of those seeds, queues their
reclassification and closes the scan. Every other record stays readable. A
neighborhood too large to hold record by record falls back to the full reapply.

The four callers that knew which records changed but passed no row now pass
those records as seeds. A caller with no record at all still reapplies.
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0823"
down_revision = "0822"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
# Each of these checks one project's rules, so an open scan joins its test.
_BARRIERS = (
    ("public.lodge_denied_access_operations(uuid,text,uuid[],text)", "r"),
    ("lodge_private.assert_complete_access_operations(uuid,text,uuid,text[])", "r"),
    ("lodge_private.network_binary_pending(uuid,text)", "rule"),
)
# The project-wide barrier runs in every governed table's policy and finds
# pending rules through a partial index. Scanned projects join it as a union
# that leaves that indexed query as it is. A bulk load opens one scan per
# written row, so the union walks the distinct scanning rules (a loose index
# scan, one probe per rule) rather than every open scan.
_PENDING_PROJECTS = "public.lodge_pending_access_projects()"
_PENDING_TAIL = "p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)\n$function$"
_SCANNED_PROJECTS = (
    "p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)\n"
    "    UNION\n"
    "    SELECT r.project_id FROM (\n"
    "        WITH RECURSIVE scanning(rule_id) AS (\n"
    "            (SELECT rule_id FROM lodge_private.access_dependent_scans\n"
    "             ORDER BY rule_id LIMIT 1)\n"
    "            UNION ALL\n"
    "            SELECT (SELECT s.rule_id FROM lodge_private.access_dependent_scans s\n"
    "                    WHERE s.rule_id > scanning.rule_id ORDER BY s.rule_id LIMIT 1)\n"
    "            FROM scanning WHERE scanning.rule_id IS NOT NULL)\n"
    "        SELECT rule_id FROM scanning WHERE rule_id IS NOT NULL) scanning\n"
    "    JOIN public.access_rules r ON r.id=scanning.rule_id "
    "JOIN public.projects p ON p.id=r.project_id\n"
    "    WHERE r.enabled AND r.kind='classification'\n"
    "      AND coalesce(r.definition->>'target','record')='record'\n"
    "      AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? 'read')\n"
    "      AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL\n"
    "           OR p.tenant_id IS NULL "
    "OR p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)\n"
    "$function$"
)
_SEEDED_CALLERS = (
    (
        "lodge_private.on_protected_value_change()",
        "lodge_private.invalidate_rule_dependents(NEW.project_id, kind);",
        "lodge_private.invalidate_rule_dependents(NEW.project_id, kind, "
        "jsonb_build_array(jsonb_build_object('kind', kind, 'id', target)));",
    ),
    (
        "lodge_private.guard_branch_access_input()",
        "lodge_private.invalidate_rule_dependents((input.value->>'project_id')::uuid,"
        "input.value->>'resource_kind');",
        "lodge_private.invalidate_rule_dependents((input.value->>'project_id')::uuid,"
        "input.value->>'resource_kind',(SELECT jsonb_agg(jsonb_build_object("
        "'kind',input.value->>'resource_kind','id',seed)) FROM unnest(ARRAY["
        "input.value->>'resource_id',input.value->>'logical_resource_id']) seed "
        "WHERE seed IS NOT NULL));",
    ),
    (
        "lodge_private.enqueue_deleted_classification_instance()",
        "lodge_private.invalidate_rule_dependents(OLD.project_id,TG_ARGV[0]);",
        "lodge_private.invalidate_rule_dependents(OLD.project_id,TG_ARGV[0],"
        "jsonb_build_array(jsonb_build_object('kind',TG_ARGV[0],'id',OLD.id)));",
    ),
    (
        "lodge_private.on_bundle_relationship_change()",
        "lodge_private.invalidate_rule_dependents(project, 'relationship');",
        "lodge_private.invalidate_rule_dependents(project, 'relationship', (\n"
        "            SELECT jsonb_agg(DISTINCT jsonb_build_object('kind', 'entity', 'id', seed))\n"
        "            FROM lodge_bundle_observation_changes c,\n"
        "                 unnest(ARRAY[c.source_id, c.target_id]) seed\n"
        "            WHERE c.project_id = project AND seed IS NOT NULL));",
    ),
)


def _blocking(alias: str) -> str:
    return f"({alias}.applied_version<>{alias}.version AND NOT {alias}.pending_widens)"


def _blocking_or_scanning(alias: str) -> str:
    return (
        f"({_blocking(alias)} OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans "
        f"scan WHERE scan.rule_id={alias}.id))"
    )


def _replace(signature: str, old: str, new: str) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": signature},
    )
    if definition.count(old) != 1:
        raise RuntimeError(f"{signature} does not contain exactly one {old!r}")
    op.execute(definition.replace(old, new))


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`, as a replacement."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def _bound_locks() -> None:
    # The refresh barrier reads access_rules in every governed table's policy;
    # a queued exclusive lock here would stall all of those reads.
    op.execute("SET LOCAL lock_timeout='5s'")


def upgrade() -> None:
    _bound_locks()
    op.execute((_SQL / "0823_access_dependent_scans.sql").read_text())
    for signature, alias in _BARRIERS:
        _replace(signature, _blocking(alias), _blocking_or_scanning(alias))
    _replace(_PENDING_PROJECTS, _PENDING_TAIL, _SCANNED_PROJECTS)
    for signature, old, new in _SEEDED_CALLERS:
        _replace(signature, old, new)


def downgrade() -> None:
    _bound_locks()
    for signature, old, new in _SEEDED_CALLERS:
        _replace(signature, new, old)
    _replace(_PENDING_PROJECTS, _SCANNED_PROJECTS, _PENDING_TAIL)
    for signature, alias in _BARRIERS:
        _replace(signature, _blocking_or_scanning(alias), _blocking(alias))
    # Open scans become full reapplies, which the restored barrier honors.
    op.execute(
        "SELECT lodge_private.reapply_classification_rules(ARRAY("
        "SELECT DISTINCT rule_id FROM lodge_private.access_dependent_scans))"
    )
    op.execute(
        _function(
            "0790_access_record_holds_selected_types.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.invalidate_rule_dependents(\n"
            "    p_project uuid, p_kind text, p_old jsonb, p_new jsonb",
        )
    )
    op.execute("DROP FUNCTION lodge_private.invalidate_rule_dependents(uuid, text, jsonb)")
    op.execute(
        "DROP FUNCTION lodge_private.invalidate_rule_dependents(uuid, text, jsonb, jsonb, jsonb)"
    )
    op.execute("DROP FUNCTION lodge_private.dependent_seeds(text, jsonb[])")
    op.execute("DROP FUNCTION lodge_private.reapply_classification_rules(uuid[])")
    op.execute("DROP TABLE lodge_private.access_dependent_scans")
