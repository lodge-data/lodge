"""Frozen DDL for the readiness change log triggers.

Stored merge readiness (``project_branch_readiness``) stays valid until a row
it depended on changes. Graph readiness reads four tables beyond the commit
tree; each gets statement-level triggers over its transition tables that append
one ``project_branch_readiness_log`` row per statement and project, holding
every id the statement touched:

* ``entities``: the row ids;
* ``entity_relationships``: the row ids and both endpoints, old and new, so a
  relationship added to or removed from Main reaches the entities it joins;
* ``ontology_relationship_contributions``: the relationship ids (evidence);
* ``project_branch_changes``: resource and logical ids, on insert, delete, and
  an update that changes what readiness compares (fingerprint, identity or
  change type). Staging and committing rewrite ledger rows without changing
  those, and are not logged.

An update in a Main compaction transaction (``lodge.main_compaction = on``, set
transaction-locally by ``compaction_batches.begin_batch``, 0603) is not logged:
compaction only relabels member rows to base, which changes no Main-visible
state, and logging it would put every compacted id in the log.

Append-only (see ``generated_triggers``): a migration installs the statements
of its revision.
"""

from __future__ import annotations

from typing import NamedTuple

LOG_TABLE = "project_branch_readiness_log"
#: Set by Main compaction for its relabel transactions (migration 0603).
COMPACTING = "current_setting('lodge.main_compaction', true) = 'on'"
TRIGGER_PREFIX = "trg_lodge_readiness_log"


class LoggedTable(NamedTuple):
    table: str
    #: Columns whose values are logged as touched ids.
    columns: tuple[str, ...]
    #: Columns whose change makes an update worth logging; () logs every update.
    compared: tuple[str, ...] = ()


LOGGED_TABLES: tuple[LoggedTable, ...] = (
    LoggedTable("entities", ("id",)),
    LoggedTable("entity_relationships", ("id", "from_entity_id", "to_entity_id")),
    LoggedTable("ontology_relationship_contributions", ("relationship_id",)),
    LoggedTable(
        "project_branch_changes",
        ("resource_id", "logical_resource_id"),
        ("after_fingerprint", "logical_resource_id", "change_type", "resource_id"),
    ),
)


def _function(spec: LoggedTable) -> str:
    return f"{TRIGGER_PREFIX}_{spec.table}"


def _insert(spec: LoggedTable, sources: list[str]) -> str:
    touched = " UNION ALL ".join(
        f"SELECT changed.project_id, changed.{column} AS id FROM {source}"
        for source in sources
        for column in spec.columns
    )
    return f"""
    INSERT INTO {LOG_TABLE} (project_id, table_name, ids)
    SELECT touched.project_id, TG_TABLE_NAME, array_agg(DISTINCT touched.id)
      FROM ({touched}) touched
     WHERE touched.project_id IS NOT NULL AND touched.id IS NOT NULL
     GROUP BY touched.project_id;"""


def _function_sql(spec: LoggedTable) -> str:
    new, old = "lodge_new_rows AS changed", "lodge_old_rows AS changed"
    update = _insert(spec, [new, old])
    if spec.compared:
        moved = " OR ".join(f"n.{c} IS DISTINCT FROM o.{c}" for c in spec.compared)
        changed = (
            "(SELECT n.* FROM lodge_new_rows n JOIN lodge_old_rows o USING (id) "
            f"WHERE {moved}) AS changed"
        )
        previous = (
            "(SELECT o.* FROM lodge_old_rows o JOIN lodge_new_rows n USING (id) "
            f"WHERE {moved}) AS changed"
        )
        update = _insert(spec, [changed, previous])
    return f"""
CREATE OR REPLACE FUNCTION {_function(spec)}() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN{_insert(spec, [new])}
    ELSIF TG_OP = 'UPDATE' THEN
    IF {COMPACTING} THEN
        RETURN NULL;
    END IF;{update}
    ELSE{_insert(spec, [old])}
    END IF;
    RETURN NULL;
END;
$$"""


def install_statements(tables: tuple[LoggedTable, ...] = LOGGED_TABLES) -> list[str]:
    statements: list[str] = []
    for spec in tables:
        statements.append(_function_sql(spec))
        for event, transitions in (
            ("insert", "NEW TABLE AS lodge_new_rows"),
            ("update", "OLD TABLE AS lodge_old_rows NEW TABLE AS lodge_new_rows"),
            ("delete", "OLD TABLE AS lodge_old_rows"),
        ):
            trigger = f"{TRIGGER_PREFIX}_{event}"
            statements += [
                f"DROP TRIGGER IF EXISTS {trigger} ON {spec.table}",
                f"CREATE TRIGGER {trigger} AFTER {event.upper()} ON {spec.table} "
                f"REFERENCING {transitions} FOR EACH STATEMENT "
                f"EXECUTE FUNCTION {_function(spec)}()",
            ]
    return statements


def drop_statements(tables: tuple[LoggedTable, ...] = LOGGED_TABLES) -> list[str]:
    statements: list[str] = []
    for spec in tables:
        for event in ("insert", "update", "delete"):
            statements.append(f"DROP TRIGGER IF EXISTS {TRIGGER_PREFIX}_{event} ON {spec.table}")
        statements.append(f"DROP FUNCTION IF EXISTS {_function(spec)}()")
    return statements


__all__ = [
    "LOGGED_TABLES",
    "LOG_TABLE",
    "TRIGGER_PREFIX",
    "LoggedTable",
    "drop_statements",
    "install_statements",
]
