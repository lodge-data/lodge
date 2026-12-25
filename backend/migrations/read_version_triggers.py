"""Frozen DDL for the read-cache change log triggers.

A cached read is valid only while nothing it read has changed. Every table an
entity read reads (see ``VERSIONED_TABLES``) carries statement-level triggers
over its transition tables that append one ``read_cache_changes`` row per
project and transaction. The rows are the project's data version: a reader
takes ``(max(id), count(*))`` of its project's rows, and any committed write
changes the pair. ``count(*)`` is part of the pair because identity values are
taken when the statement runs, not when the transaction commits; a transaction
that committed late with a lower ``id`` leaves ``max(id)`` unchanged and raises
the count.

Statement-level triggers cover every writer: ORM flushes, Core statements,
``COPY``, ``INSERT ... ON CONFLICT`` (both the insert and update triggers fire),
cascades and ad hoc SQL. No Python call site can forget to bump a version.

Append-only (see ``generated_triggers``): a migration installs the statements
of its revision.
"""

from __future__ import annotations

from typing import NamedTuple

from backend.migrations.generated_triggers import TableTriggers
from backend.migrations.generated_triggers import drop_statements as drop_family
from backend.migrations.generated_triggers import install_statements as install_family

LOG_TABLE = "read_cache_changes"
TRIGGER_PREFIX = "trg_lodge_rcv"
FUNCTION_PREFIX = "lodge_rcv"
TRUNCATE_FUNCTION = f"{FUNCTION_PREFIX}_truncate"

#: Placeholder for the transition table inside a ``VersionedTable.projects`` query.
ROWS = "{rows}"


class VersionedTable(NamedTuple):
    table: str
    #: ``SELECT`` of the project ids a changed row belongs to, reading the
    #: transition table named by ``ROWS``.
    projects: str


DIRECT = f"SELECT project_id FROM {ROWS} WHERE project_id IS NOT NULL"

# Effective-membership rows are keyed by revision; the revision names the project.
VIA_REVISION = f"""SELECT revision.project_id
          FROM (SELECT DISTINCT revision_id FROM {ROWS}) changed
          JOIN entity_graph_revisions revision ON revision.id = changed.revision_id"""

# A marking assignment names its target by id, and the read gates do not filter
# assignments by tenant (a project moved between tenants keeps them), so a change
# can reach any project's reads.
ALL_PROJECTS = f"""SELECT project.id FROM projects project
          WHERE EXISTS (SELECT 1 FROM {ROWS})"""

# An avatar names its project, or, for the few asset kinds that are not project
# scoped, only its tenant.
DIRECT_OR_TENANT = f"""SELECT project_id FROM {ROWS} WHERE project_id IS NOT NULL
        UNION
        SELECT project.id
          FROM (SELECT DISTINCT tenant_id FROM {ROWS} WHERE project_id IS NULL) changed
          JOIN projects project
            ON project.tenant_id = changed.tenant_id
            OR (project.tenant_id IS NULL AND changed.tenant_id IS NULL)"""

VERSIONED_TABLES: tuple[VersionedTable, ...] = (
    VersionedTable("entities", DIRECT),
    VersionedTable("ontology_property_values", DIRECT),
    VersionedTable("ontology_property_definitions", DIRECT),
    VersionedTable("entity_type_definitions", DIRECT),
    VersionedTable("entity_profiles", DIRECT),
    VersionedTable("entity_search_terms", DIRECT),
    VersionedTable("entity_graph_revisions", DIRECT),
    VersionedTable("entity_graph_revision_memberships", DIRECT),
    VersionedTable("entity_graph_effective_memberships", VIA_REVISION),
    VersionedTable("entity_graph_effective_membership_completions", VIA_REVISION),
    VersionedTable("project_branch_changes", DIRECT),
    VersionedTable("project_main_members", DIRECT),
    VersionedTable("subject_scope_policies", DIRECT),
    VersionedTable("access_marking_assignments", ALL_PROJECTS),
    VersionedTable("asset_avatars", DIRECT_OR_TENANT),
)


#: The inputs of a read that returns relationships, versioned by a later revision than
#: ``VERSIONED_TABLES`` so a database that has not run it still serves every entity read
#: from the cache. A bundled relationship is visible only once its source row's
#: contribution and its projection run exist (they commit after the bundle), so those two
#: tables version the same reads the bundle and mapping tables do.
RELATIONSHIP_VERSIONED_TABLES: tuple[VersionedTable, ...] = (
    VersionedTable("entity_relationships", DIRECT),
    VersionedTable("tabular_relationship_bundles", DIRECT),
    VersionedTable("tabular_ontology_mappings", DIRECT),
    VersionedTable("entity_tabular_contributions", DIRECT),
    VersionedTable("ontology_projection_runs", DIRECT),
)


class PointerTable(NamedTuple):
    """A table whose row carries the active-revision pointer of a scope."""

    table: str
    #: Expression over ``NEW`` naming the project the row's pointer belongs to.
    project: str


#: The pointer picks which graph revision a read resolves entities through, and
#: ``identity_resolution/revisions/revisions_lifecycle_ops.py`` repairs it from the
#: revision table without writing any versioned table. A row-level trigger that
#: fires only when the pointer changes keeps every other write to these hot rows
#: (member counts, settings, tenant moves) from invalidating the cache.
POINTER_TABLES: tuple[PointerTable, ...] = (
    PointerTable("projects", "NEW.id"),
    PointerTable("project_branches", "NEW.project_id"),
)
POINTER_COLUMN = "active_entity_graph_revision_id"

_NEW = "lodge_new_rows"
_OLD = "lodge_old_rows"


def function_name(table: str) -> str:
    return f"{FUNCTION_PREFIX}_{table}"


def _touch(sources: list[str]) -> str:
    union = "\n        UNION\n        ".join(sources)
    return f"""
        INSERT INTO {LOG_TABLE} (project_id)
        SELECT touched.project_id FROM (
        {union}
        ) AS touched(project_id)
        ON CONFLICT (project_id, xact_id) DO NOTHING;"""


def _function_body(spec: VersionedTable) -> str:
    new = spec.projects.replace(ROWS, _NEW)
    old = spec.projects.replace(ROWS, _OLD)
    return f"""    IF TG_OP = 'INSERT' THEN{_touch([new])}
    ELSIF TG_OP = 'UPDATE' THEN{_touch([new, old])}
    ELSE{_touch([old])}
    END IF;
    RETURN NULL;"""


_TRUNCATE_BODY = f"""    INSERT INTO {LOG_TABLE} (project_id)
    SELECT project.id FROM projects project
    ON CONFLICT (project_id, xact_id) DO NOTHING;
    RETURN NULL;"""

_EVENTS = (
    ("insert", "AFTER INSERT", "REFERENCING NEW TABLE AS lodge_new_rows"),
    (
        "update",
        "AFTER UPDATE",
        "REFERENCING OLD TABLE AS lodge_old_rows NEW TABLE AS lodge_new_rows",
    ),
    ("delete", "AFTER DELETE", "REFERENCING OLD TABLE AS lodge_old_rows"),
)


def pointer_function_name(table: str) -> str:
    return f"{FUNCTION_PREFIX}_pointer_{table}"


def pointer_trigger_name() -> str:
    return f"{TRIGGER_PREFIX}_pointer"


def _pointer_family(spec: PointerTable) -> TableTriggers:
    body = f"""    INSERT INTO {LOG_TABLE} (project_id) VALUES ({spec.project})
    ON CONFLICT (project_id, xact_id) DO NOTHING;
    RETURN NULL;"""
    clause = (
        f"AFTER UPDATE OF {POINTER_COLUMN} ON {spec.table} FOR EACH ROW "
        f"WHEN (OLD.{POINTER_COLUMN} IS DISTINCT FROM NEW.{POINTER_COLUMN}) "
        f"EXECUTE FUNCTION {pointer_function_name(spec.table)}()"
    )
    return TableTriggers(
        table=spec.table,
        functions=((pointer_function_name(spec.table), body),),
        triggers=((pointer_trigger_name(), clause),),
    )


def families(
    tables: tuple[VersionedTable, ...] = VERSIONED_TABLES,
    pointers: tuple[PointerTable, ...] = POINTER_TABLES,
) -> list[TableTriggers]:
    """One ``generated_triggers`` family per table, led by the shared truncate function.

    The truncate function belongs to no table, so its family comes first on install
    and, because ``drop_statements`` reverses the order, last on drop.
    """

    result = [
        TableTriggers(
            table=LOG_TABLE, functions=((TRUNCATE_FUNCTION, _TRUNCATE_BODY),), triggers=()
        )
    ]
    for spec in tables:
        function = function_name(spec.table)
        triggers = tuple(
            (
                f"{TRIGGER_PREFIX}_{event}",
                f"{when} ON {spec.table} {transitions} FOR EACH STATEMENT "
                f"EXECUTE FUNCTION {function}()",
            )
            for event, when, transitions in _EVENTS
        ) + (
            (
                f"{TRIGGER_PREFIX}_truncate",
                f"AFTER TRUNCATE ON {spec.table} FOR EACH STATEMENT "
                f"EXECUTE FUNCTION {TRUNCATE_FUNCTION}()",
            ),
        )
        result.append(
            TableTriggers(
                table=spec.table,
                functions=((function, _function_body(spec)),),
                triggers=triggers,
            )
        )
    result.extend(_pointer_family(spec) for spec in pointers)
    return result


def trigger_names() -> list[str]:
    """Every trigger name the family installs on one table."""

    return [f"{TRIGGER_PREFIX}_{event}" for event in ("insert", "update", "delete", "truncate")]


def installed_trigger_count(*, relationships: bool = False) -> int:
    """How many enabled family triggers a database with the family installed holds.

    ``relationships`` counts the relationship inputs instead of the entity ones.
    """

    if relationships:
        return len(RELATIONSHIP_VERSIONED_TABLES) * len(trigger_names())
    return len(VERSIONED_TABLES) * len(trigger_names()) + len(POINTER_TABLES)


def install_statements(
    tables: tuple[VersionedTable, ...] = VERSIONED_TABLES,
    pointers: tuple[PointerTable, ...] = POINTER_TABLES,
) -> list[str]:
    return install_family(families(tables, pointers))


def drop_statements(
    tables: tuple[VersionedTable, ...] = VERSIONED_TABLES,
    pointers: tuple[PointerTable, ...] = POINTER_TABLES,
) -> list[str]:
    return drop_family(reversed(families(tables, pointers)))


__all__ = [
    "DIRECT",
    "DIRECT_OR_TENANT",
    "LOG_TABLE",
    "ALL_PROJECTS",
    "POINTER_COLUMN",
    "POINTER_TABLES",
    "RELATIONSHIP_VERSIONED_TABLES",
    "PointerTable",
    "ROWS",
    "TRIGGER_PREFIX",
    "TRUNCATE_FUNCTION",
    "VERSIONED_TABLES",
    "VIA_REVISION",
    "VersionedTable",
    "drop_statements",
    "families",
    "function_name",
    "install_statements",
    "installed_trigger_count",
    "pointer_function_name",
    "pointer_trigger_name",
    "trigger_names",
]
