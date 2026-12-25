"""Frozen DDL for the branch foreign-target registry triggers.

Each covered fact table gets:

* a statement-level ``AFTER INSERT`` trigger over the transition table, which
  records ``(branch, table, kind, target)`` for each new branch row whose
  target does not carry the same label. A Main-only statement returns after
  one pass over the transition table without touching any index.
* a row-level ``AFTER UPDATE OF <targets>, project_branch_id`` trigger whose
  ``WHEN`` clause admits only branch rows whose target or label changed.
  Postgres refuses transition tables on triggers with a column list, and a
  statement-level update trigger without one would capture every row of
  every relabel, so the update path is row-level and filtered before it runs.

A row-level insert trigger (``WHEN (NEW.project_branch_id IS NOT NULL)``)
would spare Main statements the transition table, but on 100k-row inserts
Main-only statements paid within noise either way (0-5%), while branch
statements onto Main targets ran 20-40% slower than with this statement-level
form, and branch materializations are the writes this registry exists for.

Append-only (see ``generated_triggers``): migrations call :func:`families`
with their own snapshot of the covered columns.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from backend.migrations.generated_triggers import TableTriggers, group_by_table, identifier

REGISTRY_TABLE = "project_branch_foreign_targets"
TRIGGER_PREFIX = "trg_lodge_ft"
TARGET_TABLES: dict[str, str] = {"entity": "entities", "relationship": "entity_relationships"}
_LABEL = "project_branch_id"


class ForeignTargetColumn(NamedTuple):
    table: str
    column: str
    kind: str

    @property
    def target_table(self) -> str:
        return TARGET_TABLES[self.kind]


def _registry_insert(branch: str, target: str, kind: str) -> str:
    return (
        f"INSERT INTO {REGISTRY_TABLE} (branch_id, table_name, target_kind, target_id, project_id)"
        f"\nSELECT {branch}, TG_TABLE_NAME, '{kind}', {target}, branch.project_id"
    )


def _not_branch_owned(spec: ForeignTargetColumn, branch: str, target: str) -> str:
    return (
        f"NOT EXISTS (SELECT 1 FROM {spec.target_table} target "
        f"WHERE target.id = {target} AND target.{_LABEL} = {branch})"
    )


def _from_transition(spec: ForeignTargetColumn) -> str:
    # DISTINCT before the probes: a materialization statement writes many
    # facts per target, and each distinct pair costs one PK probe.
    return f"""
{_registry_insert("pair.branch_id", "pair.target_id", spec.kind)}
  FROM (SELECT DISTINCT n.{_LABEL} AS branch_id, n.{spec.column} AS target_id
          FROM new_rows n
         WHERE n.{_LABEL} IS NOT NULL AND n.{spec.column} IS NOT NULL) pair
  JOIN project_branches branch ON branch.id = pair.branch_id
 WHERE {_not_branch_owned(spec, "pair.branch_id", "pair.target_id")}
ON CONFLICT DO NOTHING;"""


def _from_row(spec: ForeignTargetColumn) -> str:
    branch, target = f"NEW.{_LABEL}", f"NEW.{spec.column}"
    return f"""
IF {target} IS NOT NULL AND (OLD.{spec.column} IS DISTINCT FROM {target}
                             OR OLD.{_LABEL} IS DISTINCT FROM {branch}) THEN
{_registry_insert(branch, target, spec.kind)}
  FROM project_branches branch
 WHERE branch.id = {branch} AND {_not_branch_owned(spec, branch, target)}
ON CONFLICT DO NOTHING;
END IF;"""


def families(columns: Iterable[ForeignTargetColumn]) -> list[TableTriggers]:
    """The triggers for every table in ``columns`` (version 1 of this family)."""

    result = []
    for table, specs in group_by_table(columns).items():
        insert_function = identifier(f"lodge_fti_{table}")
        update_function = identifier(f"lodge_ftu_{table}")
        watched = [*(spec.column for spec in specs), _LABEL]
        changed = " OR ".join(f"OLD.{c} IS DISTINCT FROM NEW.{c}" for c in watched)
        insert_body = (
            f"IF NOT EXISTS (SELECT 1 FROM new_rows WHERE {_LABEL} IS NOT NULL) THEN\n"
            "RETURN NULL;\nEND IF;"
            + "".join(_from_transition(spec) for spec in specs)
            + "\nRETURN NULL;"
        )
        update_body = "".join(_from_row(spec) for spec in specs) + "\nRETURN NULL;"
        result.append(
            TableTriggers(
                table=table,
                functions=((insert_function, insert_body), (update_function, update_body)),
                triggers=(
                    (
                        identifier(f"trg_{insert_function}"),
                        f"AFTER INSERT ON {table} REFERENCING NEW TABLE AS new_rows "
                        f"FOR EACH STATEMENT EXECUTE FUNCTION {insert_function}()",
                    ),
                    (
                        identifier(f"trg_{update_function}"),
                        f"AFTER UPDATE OF {', '.join(watched)} ON {table} FOR EACH ROW "
                        f"WHEN (NEW.{_LABEL} IS NOT NULL AND ({changed})) "
                        f"EXECUTE FUNCTION {update_function}()",
                    ),
                ),
            )
        )
    return result
