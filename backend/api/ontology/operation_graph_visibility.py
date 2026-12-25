"""Which rows an operation run's graph input covered, and whether a caller sees them all.

A function-backed run records the exact graph it evaluated. That record, and
the run result that describes it, are visible only to a caller who can read
every entity, relationship, and protected value the graph covers under the
current access rules. Row-level security on the caller's governed session
decides what is readable; ``graph_snapshot_visible`` states the rule once; the
run read and the input snapshot read both apply it.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any, Literal

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.input_snapshots import (
    SNAPSHOT_INDEX_KEY,
    SNAPSHOT_SHA_KEY,
)
from backend.modules.permissions.data_access.record_admission import assert_governed


def load_caller_entities(
    session: Session,
    entity_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, Entity]:
    """The requested entities the caller can read; the rest are absent.

    Row-level security decides, so the session must be the caller's governed
    connection; a system connection is refused rather than reading everything.
    """

    if not entity_ids:
        return {}
    assert_governed(session)
    return {
        row.id: row
        for row in session.exec(select(Entity).where(col(Entity.id).in_(entity_ids))).all()
    }


def load_relationships(
    session: Session,
    relationship_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, EntityRelationship]:
    """The requested relationships the caller can read (row-level security)."""
    if not relationship_ids:
        return {}
    assert_governed(session)
    return {
        row.id: row
        for row in session.exec(
            select(EntityRelationship).where(col(EntityRelationship.id).in_(relationship_ids))
        ).all()
    }


def graph_snapshot_ids(
    run: OntologyOperationRun,
) -> tuple[set[uuid.UUID], set[uuid.UUID], bool]:
    """Entity and relationship ids the run's graph input covered, and whether they parsed.

    A malformed record is reported invalid so the caller withholds the result
    rather than judging visibility from a partial id set.
    """

    result = run.result if isinstance(run.result, dict) else {}
    if SNAPSHOT_INDEX_KEY not in result and SNAPSHOT_SHA_KEY not in result:
        return set(), set(), True
    index = result.get(SNAPSHOT_INDEX_KEY)
    if not isinstance(index, dict):
        return set(), set(), False
    entity_ids, entities_valid = _ids(index.get("entity_ids"))
    relationship_ids, relationships_valid = _ids(index.get("relationship_ids"))
    return entity_ids, relationship_ids, entities_valid and relationships_valid


def graph_snapshot_visible(
    run: OntologyOperationRun,
    *,
    entity_ids: set[uuid.UUID],
    relationship_ids: set[uuid.UUID],
    ids_valid: bool,
    entities_by_id: dict[uuid.UUID, Entity],
    relationships_by_id: dict[uuid.UUID, EntityRelationship],
    withheld_entity_ids: set[uuid.UUID],
    withheld_relationships: set[uuid.UUID],
) -> bool:
    """Whether the caller can see every entity and edge the graph input covered.

    ``entities_by_id`` holds only entities the caller can read. A partial view
    would both leak data and misrepresent the audit, so any missing, foreign,
    or withheld row hides the whole graph.
    """

    if not ids_valid:
        return False
    for entity_id in entity_ids:
        entity = entities_by_id.get(entity_id)
        if (
            entity is None
            or entity.project_id != run.project_id
            or entity.tenant_id != run.tenant_id
            or entity_id in withheld_entity_ids
        ):
            return False
    for relationship_id in relationship_ids:
        relationship = relationships_by_id.get(relationship_id)
        if (
            relationship is None
            or relationship.project_id != run.project_id
            or relationship.tenant_id != run.tenant_id
            or relationship_id in withheld_relationships
        ):
            return False
    return True


def temporal_sources_visible(session: Session, run: OntologyOperationRun) -> bool:
    """A single run's graph retains access to its temporal source tables."""
    return temporal_sources_visibility(session, [run]).get(run.id, False)


def temporal_sources_visibility(
    session: Session,
    runs: list[OntologyOperationRun],
    *,
    operation: Literal["read", "export"] = "read",
) -> dict[uuid.UUID, bool]:
    """Batch-check source access, including legacy snapshots with no source receipt."""
    from backend.core.auth.api_key_origin import current_api_key_origin
    from backend.modules.api_keys.merge_grant import keys_without_scope
    from backend.modules.ontology.timeseries.source_asset_access import source_asset_access
    from backend.modules.ontology.timeseries.sql import TimeSeriesReadError

    decisions: dict[uuid.UUID, bool] = {}
    legacy = []
    by_project: dict[uuid.UUID, list[tuple[OntologyOperationRun, list]]] = {}
    for run in runs:
        result = run.result if isinstance(run.result, dict) else {}
        index = result.get(SNAPSHOT_INDEX_KEY)
        if index is None and SNAPSHOT_SHA_KEY not in result:
            decisions[run.id] = True
            continue
        if not isinstance(index, dict):
            decisions[run.id] = False
            continue
        sources = index.get("timeseries_sources")
        if sources is None:
            legacy.append(run)
            continue
        if not isinstance(sources, list):
            decisions[run.id] = False
            continue
        parsed = []
        try:
            for source in sources:
                if not isinstance(source, dict) or not isinstance(source.get("columns"), list):
                    raise ValueError
                columns = source["columns"]
                if not all(isinstance(column, str) and column for column in columns):
                    raise ValueError
                parsed.append(
                    (uuid.UUID(source["datatable_id"]), uuid.UUID(source["mapping_id"]), columns)
                )
        except (KeyError, TypeError, ValueError):
            decisions[run.id] = False
            continue
        if parsed:
            by_project.setdefault(run.project_id, []).append((run, parsed))
        else:
            decisions[run.id] = True

    if legacy:
        rows = session.execute(
            text(
                "SELECT operation_run_id,project_id,tenant_id,sha256, "
                "encode(public.digest(convert_to(snapshot,'UTF8'),'sha256'),'hex')=sha256 "
                "AS intact, CASE WHEN jsonb_typeof(snapshot::jsonb->'entities')='array' "
                "THEN NOT EXISTS ("
                "SELECT 1 FROM jsonb_array_elements(snapshot::jsonb->'entities') e "
                "WHERE jsonb_typeof(e)<>'object' OR e ? 'timeseries_snapshot') "
                "ELSE false END AS safe "
                "FROM ontology_operation_input_snapshots "
                "WHERE operation_run_id=ANY(CAST(:run_ids AS uuid[]))"
            ),
            {"run_ids": [run.id for run in legacy]},
        ).all()
        snapshots = {row.operation_run_id: row for row in rows}
        for run in legacy:
            row = snapshots.get(run.id)
            result = run.result if isinstance(run.result, dict) else {}
            decisions[run.id] = bool(
                row is not None
                and row.project_id == run.project_id
                and row.tenant_id == run.tenant_id
                and row.sha256 == result.get(SNAPSHOT_SHA_KEY)
                and row.intact
                and row.safe
            )

    def visible(access, parsed) -> bool:
        return all(
            table in access.tables
            and mapping in access.mappings
            and not {column.casefold() for column in columns}.intersection(
                access.hidden_columns[table]
            )
            for table, mapping, columns in parsed
        )

    def check(project, entries):
        refs = [ref for _run, parsed in entries for ref in parsed]
        return source_asset_access(
            session,
            project_id=project,
            table_ids=[ref[0] for ref in refs],
            mapping_ids=[ref[1] for ref in refs],
            operation=operation,
        )

    for project, entries in by_project.items():
        if keys_without_scope(
            session,
            current_api_key_origin(),
            "read:documents",
            project_id=project,
            tenant_id=entries[0][0].tenant_id,
        ):
            decisions.update({run.id: False for run, _parsed in entries})
            continue
        try:
            access = check(project, entries)
        except TimeSeriesReadError:
            # One broken source must not hide other runs on the same page.
            for run, parsed in entries:
                try:
                    decisions[run.id] = visible(check(project, [(run, parsed)]), parsed)
                except TimeSeriesReadError:
                    decisions[run.id] = False
        else:
            decisions.update({run.id: visible(access, parsed) for run, parsed in entries})
    return decisions


def _ids(values: Any) -> tuple[set[uuid.UUID], bool]:
    parsed: set[uuid.UUID] = set()
    if not isinstance(values, list):
        return parsed, False
    for value in values:
        if not isinstance(value, str):
            return parsed, False
        try:
            parsed.add(uuid.UUID(value))
        except ValueError:
            return parsed, False
    return parsed, True


__all__ = [
    "graph_snapshot_ids",
    "graph_snapshot_visible",
    "load_caller_entities",
    "load_relationships",
    "temporal_sources_visible",
    "temporal_sources_visibility",
]
