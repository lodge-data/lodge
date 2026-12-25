"""Merge readiness: no mapping left referencing a table or mapping the branch deletes.

A tabular mapping's relationships name other assets by id: the mapping whose
entities they point at (``target_mapping_id``), that mapping's table
(``target_datatable_id``), and the table holding the pairs (``join_table_id``).
A merge applies the branch's deletions by purging those rows, and a mapping
goes with its table. Nothing else follows the ids, so a mapping that survives
the merge can be left naming an asset that no longer exists; every refresh of
it then fails ("target_mapping_id is not active") with no way back but an edit.
That happened on 10 September 2026: a branch deleted a project's organization
table, the merge purged it and its mapping, and the alumni roster's
``affiliated_with`` relationship kept pointing at both.

This check runs before the merge, so the branch either keeps the asset or
commits the edit that stops using it. A removed target mapping is not dangling
when a surviving mapping carries its lineage, either by declaring it replaces
it (``replaces_mapping_id``) or as a newer version on its table: references
follow a mapping's lineage, so they resolve to that successor.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import mapping_lineage_key
from backend.modules.ontology.tabular_mapping.replacement import REPLACES_MAPPING_ID_KEY
from backend.modules.project_branches.commit_tree import entries_of_kinds

#: The relationship-mapping fields that name another table or mapping.
_TABLE_REFERENCES = ("target_datatable_id", "join_table_id")
_MAPPING_REFERENCE = "target_mapping_id"
_KINDS = ("datatable", "tabular_ontology_mapping")


def _deleted_ids(entries: Iterable[tuple[Any, ...]], kind: str) -> set[uuid.UUID]:
    found: set[uuid.UUID] = set()
    for resource_kind, change_type, resource_id, logical_resource_id in entries:
        if resource_kind == kind and change_type == "deleted":
            found.update(value for value in (resource_id, logical_resource_id) if value)
    return found


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def _table_lineage_key(row: TabularOntologyMapping) -> tuple[uuid.UUID, Any]:
    return row.datatable_id, mapping_lineage_key(row.mapping_config)


def mapping_reference_dependencies(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit | None,
) -> tuple[int, list[str]]:
    """References from mappings that survive the merge to assets it removes.

    Returns the number of dangling references and readable examples.
    """

    if commit is None:
        return 0, []
    # One read of the tree's table and mapping entries; graph entries, which
    # can number in the hundreds of thousands, never leave the database.
    entries = entries_of_kinds(
        session,
        commit,
        _KINDS,
        columns=("resource_kind", "change_type", "resource_id", "logical_resource_id"),
    )
    deleted_tables = _deleted_ids(entries, "datatable")
    deleted_mappings = _deleted_ids(entries, "tabular_ontology_mapping")
    if not deleted_tables and not deleted_mappings:
        return 0, []

    # After the merge Main holds its own mappings, except those the branch
    # replaces or deletes, plus the branch's committed live mappings.
    committed_live = {
        resource_id
        for kind, change_type, resource_id, _ in entries
        if kind == "tabular_ontology_mapping" and change_type != "deleted"
    }
    replaced_on_main = {
        logical_resource_id
        for kind, _, _, logical_resource_id in entries
        if kind == "tabular_ontology_mapping" and logical_resource_id
    }
    mapping = TabularOntologyMapping
    rows = session.exec(
        select(mapping)
        .where(col(mapping.project_id) == branch.project_id)
        .where(
            or_(
                main_owned_clause(mapping),
                col(mapping.project_branch_id) == branch.id,
            )
        )
        .execution_options(include_all_project_branches=True)
    ).all()

    # A mapping is removed with its table, whichever side owns it.
    removed = set(deleted_mappings)
    removed.update(row.id for row in rows if row.datatable_id in deleted_tables)

    def survives(row: TabularOntologyMapping) -> bool:
        if row.id in removed or row.status != "active":
            return False
        if row.project_branch_id == branch.id:
            return row.id in committed_live
        return row.id not in replaced_on_main

    surviving = [row for row in rows if survives(row)]
    surviving_ids = {row.id for row in surviving}
    # A removed target's lineage lives on in a newer version on its table and
    # in any mapping that declares it replaces one of those versions;
    # references resolve to a surviving one of them after the merge.
    rows_by_id = {row.id: row for row in rows}
    versions_by_key: dict[tuple[uuid.UUID, Any], list[uuid.UUID]] = {}
    declared_by: dict[uuid.UUID, list[uuid.UUID]] = {}
    for row in rows:
        versions_by_key.setdefault(_table_lineage_key(row), []).append(row.id)
        replaced = _as_uuid((row.mapping_config or {}).get(REPLACES_MAPPING_ID_KEY))
        if replaced is not None:
            declared_by.setdefault(replaced, []).append(row.id)

    def carried_on(mapping_id: uuid.UUID) -> bool:
        seen: set[uuid.UUID] = set()
        pending = [mapping_id]
        while pending:
            current = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            if current in surviving_ids:
                return True
            if (row := rows_by_id.get(current)) is not None:
                pending.extend(versions_by_key[_table_lineage_key(row)])
            pending.extend(declared_by.get(current, []))
        return False

    dangling: list[str] = []
    for row in surviving:
        relationships = (row.mapping_config or {}).get("relationship_mappings") or []
        for index, relationship in enumerate(relationships):
            if not isinstance(relationship, dict):
                continue
            target_mapping = _as_uuid(relationship.get(_MAPPING_REFERENCE))
            # Whether the mapping reference resolves after the merge; it then
            # decides the target and a stored table from an earlier version of
            # it is not read.
            target_resolves = target_mapping is not None
            if target_mapping in removed and not carried_on(target_mapping):
                target_resolves = False
                dangling.append(
                    f"{row.name}: relationship {index} targets a mapping this branch removes"
                )
            for field in _TABLE_REFERENCES:
                if field == "target_datatable_id" and target_resolves:
                    continue
                table = _as_uuid(relationship.get(field))
                if table is not None and table in deleted_tables:
                    dangling.append(
                        f"{row.name}: relationship {index} {field} names a table "
                        "this branch deletes"
                    )
    return len(dangling), sorted(dangling)


__all__ = ["mapping_reference_dependencies"]
