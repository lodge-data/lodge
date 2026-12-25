"""Where an ontology type's records come from: mapping, table, and what feeds the table.

An entity type is filled by the active tabular mappings whose ``entity_type``
names it; a relationship type by those listing it in ``relationship_mappings``.
Each mapping reads one table. A table is fed by a connector
(``connector_config_id``), a pipeline step (``producer_kind`` /
``producer_ref``), a Lodge sheet it is edited in (``SpreadsheetWorkspace``
``data_source_id``), and recorded lineage edges (transforms, other tables,
documents, files). The walk follows edges upstream for at most
``MAX_DEPTH`` steps and ``MAX_NODES`` nodes.

Everything runs on the viewer's governed session. A mapping, table or upstream
asset the viewer may not read is counted, never named.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.assets.edges import AssetEdge
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.models.workspaces.app_type_reads import READ_ENTITY_TYPE, READ_RELATIONSHIP_TYPE
from backend.modules.assets import AssetKind
from backend.modules.library.items import asset_names
from backend.modules.managed_pipelines.function_materialize import (
    PIPELINE_FUNCTION_PRODUCER_KIND,
)
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.schema_repair import (
    mapping_pinned_to,
    schema_drift_is_compatible,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.data_access.record_holds import held_ids
from backend.modules.permissions.tenant_clause import tenant_clause
from backend.modules.schema_history.drift import schema_drift

#: Upstream steps followed from a mapped table.
MAX_DEPTH = 6
#: Upstream assets examined for one project's mapped tables, in total.
MAX_NODES = 300
#: Runs a mapping finished, with or without row errors.
REFRESHED_STATUSES = ("completed", "completed_with_errors")

#: Asset kinds an upstream step may be, and whether the walk continues above them.
_FOLLOWED_KINDS: dict[str, bool] = {
    AssetKind.DATATABLE.value: True,
    AssetKind.TRANSFORM.value: True,
    AssetKind.WORKFLOW_AUTOMATION.value: True,
    AssetKind.SPREADSHEET_WORKSPACE.value: False,
    AssetKind.CONNECTOR.value: False,
    AssetKind.DOCUMENT.value: False,
    AssetKind.FILE.value: False,
    AssetKind.PUBLISHED_DATASET.value: False,
}

Ref = tuple[str, uuid.UUID]


@dataclass(frozen=True)
class Origin:
    """One readable asset upstream of a mapped table."""

    kind: str
    id: uuid.UUID
    name: str
    #: Where a connector found the rows of an upstream table (a sheet tab, a path).
    detail: str | None
    refreshed_at: datetime | None
    #: Steps above the mapped table: 1 feeds it directly.
    depth: int
    #: The ids of the assets in this chain (or the mapped table) this one feeds.
    feeds: tuple[uuid.UUID, ...] = ()
    #: The registered source a connector reads (``gmail``, ``quo``); else ``None``.
    connector_type: str | None = None


@dataclass(frozen=True)
class MappedTable:
    id: uuid.UUID
    name: str
    row_count: int
    refreshed_at: datetime | None
    #: Where a connector found the rows (a sheet tab, a file path, a stream).
    source_path: str | None


@dataclass(frozen=True)
class MappedSource:
    """One active mapping that fills a type, and the chain above its table."""

    mapping_id: uuid.UUID
    mapping_name: str
    refreshed_at: datetime | None
    refresh_paused: bool
    #: ``None`` when the viewer may not read the table.
    table: MappedTable | None
    origins: tuple[Origin, ...]
    withheld_origins: int
    #: Upstream assets hidden only while their access is re-checked (a record
    #: hold): counted, never named, and not counted in ``withheld_origins``.
    updating_origins: int = 0
    #: Why the table's columns no longer match what the mapping or its owner expect.
    layout_problem: str | None = None
    #: The table is hidden only while Lodge re-checks who may read it after its
    #: data changed (a record hold), not because the viewer may not read it.
    table_access_updating: bool = False


@dataclass
class ProjectLineage:
    entity_sources: dict[str, list[MappedSource]] = field(default_factory=dict)
    relationship_sources: dict[str, list[MappedSource]] = field(default_factory=dict)
    #: Mappings filling a type that the viewer may not read, by (kind, type name).
    withheld_mappings: dict[tuple[str, str], int] = field(default_factory=dict)
    #: Every readable asset in the chains, for matching alerts.
    #: Readable mapped tables, for layout and freshness checks.
    tables: list[DataTable] = field(default_factory=list)


def _targets(mapping: TabularOntologyMapping) -> tuple[str | None, set[str]]:
    config = mapping.mapping_config or {}
    entity_type = config.get("entity_type")
    relationships = {
        item["relationship_type"]
        for item in config.get("relationship_mappings") or []
        if isinstance(item, dict) and isinstance(item.get("relationship_type"), str)
    }
    return (entity_type if isinstance(entity_type, str) else None), relationships


def _active_mappings(session: Session, project: Project) -> list[TabularOntologyMapping]:
    mapping = TabularOntologyMapping
    return list(
        session.scalars(
            select(mapping)
            .where(
                col(mapping.project_id) == project.id,
                tenant_clause(mapping.tenant_id, project.tenant_id),
                col(mapping.status) == "active",
                branch_scope_clause(mapping),
            )
            .order_by(col(mapping.name), col(mapping.id))
        )
    )


def _mapping_refreshes(session: Session, mapping_ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime]:
    if not mapping_ids:
        return {}
    run = TabularOntologyMaterializationRun
    rows = session.execute(
        sa.select(col(run.mapping_id), sa.func.max(col(run.completed_at)))
        .where(col(run.mapping_id).in_(mapping_ids), col(run.status).in_(REFRESHED_STATUSES))
        .group_by(col(run.mapping_id))
    )
    return {mapping_id: at for mapping_id, at in rows if at is not None}


def _table_refreshes(session: Session, tables: Iterable[DataTable]) -> dict[uuid.UUID, datetime]:
    """When each table's rows last changed: its live transaction, else its last update."""
    by_transaction = {t.live_transaction_id: t.id for t in tables if t.live_transaction_id}
    refreshed = {t.id: t.updated_at for t in tables}
    if by_transaction:
        rows = session.execute(
            sa.select(col(DataTableTransaction.id), col(DataTableTransaction.committed_at)).where(
                col(DataTableTransaction.id).in_(list(by_transaction))
            )
        )
        for transaction_id, committed_at in rows:
            refreshed[by_transaction[transaction_id]] = committed_at
    return refreshed


def _edge_inputs(
    session: Session, project: Project, frontier: dict[str, set[uuid.UUID]]
) -> dict[Ref, set[Ref]]:
    """Distinct recorded upstream assets of every frontier node, one query per kind."""
    inputs: dict[Ref, set[Ref]] = defaultdict(set)
    for kind, ids in frontier.items():
        edge = AssetEdge
        tenant = tenant_clause(edge.tenant_id, project.tenant_id)
        statement = (
            sa.select(col(edge.downstream_id), col(edge.upstream_kind), col(edge.upstream_id))
            .where(
                col(edge.downstream_kind) == kind,
                col(edge.downstream_id).in_(list(ids)),
                col(edge.upstream_kind).in_(list(_FOLLOWED_KINDS)),
                tenant,
                branch_scope_clause(edge),
            )
            .distinct()
            .execution_options(include_all_project_branches=True)
        )
        for downstream_id, upstream_kind, upstream_id in session.execute(statement):
            inputs[(kind, downstream_id)].add((upstream_kind, upstream_id))
    return inputs


def _table_inputs(session: Session, tables: list[DataTable]) -> dict[Ref, set[Ref]]:
    """Inputs a table records on itself: its connector, its pipeline step, its sheet."""
    inputs: dict[Ref, set[Ref]] = defaultdict(set)
    for table in tables:
        ref = (AssetKind.DATATABLE.value, table.id)
        if table.connector_config_id is not None:
            inputs[ref].add((AssetKind.CONNECTOR.value, table.connector_config_id))
        if table.producer_kind == PIPELINE_FUNCTION_PRODUCER_KIND and table.producer_ref:
            definition = table.producer_ref.split(":", 1)[0]
            try:
                inputs[ref].add((AssetKind.WORKFLOW_AUTOMATION.value, uuid.UUID(definition)))
            except ValueError:
                # A malformed producer reference names no pipeline to show.
                pass
    if tables:
        sheet = SpreadsheetWorkspace
        rows = session.execute(
            sa.select(col(sheet.data_source_id), col(sheet.id)).where(
                col(sheet.data_source_id).in_([t.id for t in tables]),
                col(sheet.archived_at).is_(None),
                branch_scope_clause(sheet),
            )
        )
        for table_id, sheet_id in rows:
            inputs[(AssetKind.DATATABLE.value, table_id)].add(
                (AssetKind.SPREADSHEET_WORKSPACE.value, sheet_id)
            )
    return inputs


def _by_kind(refs: Iterable[Ref]) -> dict[str, list[uuid.UUID]]:
    by_kind: dict[str, list[uuid.UUID]] = defaultdict(list)
    for kind, asset_id in refs:
        by_kind[kind].append(asset_id)
    return by_kind


def _hidden(session: Session, project: Project, refs: Iterable[Ref]) -> set[Ref]:
    return {
        (kind, asset_id)
        for kind, ids in _by_kind(refs).items()
        for asset_id in hidden_ids(session, project.id, AssetKind(kind), ids)
    }


def _held(session: Session, refs: Iterable[Ref]) -> set[Ref]:
    """The hidden refs a record hold hides: their access is being re-checked."""
    return {
        (kind, asset_id)
        for kind, ids in _by_kind(refs).items()
        for asset_id in held_ids(session, AssetKind(kind), ids)
    }


@dataclass
class _Walk:
    """Every node reached above the mapped tables, and each node's direct inputs."""

    inputs: dict[Ref, set[Ref]] = field(default_factory=dict)
    hidden: set[Ref] = field(default_factory=set)
    #: The hidden refs that are hidden only by a record hold.
    held: set[Ref] = field(default_factory=set)
    tables: dict[uuid.UUID, DataTable] = field(default_factory=dict)


def _walk(session: Session, project: Project, mapped: list[DataTable]) -> _Walk:
    walk = _Walk(tables={t.id: t for t in mapped})
    frontier: set[Ref] = {(AssetKind.DATATABLE.value, t.id) for t in mapped}
    seen = set(frontier)
    for _ in range(MAX_DEPTH):
        if not frontier:
            break
        by_kind: dict[str, set[uuid.UUID]] = defaultdict(set)
        for kind, asset_id in frontier:
            by_kind[kind].add(asset_id)
        found = _edge_inputs(session, project, by_kind)
        frontier_tables = [
            walk.tables[asset_id]
            for kind, asset_id in frontier
            if kind == AssetKind.DATATABLE.value and asset_id in walk.tables
        ]
        for ref, refs in _table_inputs(session, frontier_tables).items():
            found.setdefault(ref, set()).update(refs)
        new = {ref for refs in found.values() for ref in refs} - seen
        new = set(sorted(new)[: max(0, MAX_NODES - len(seen))])
        hidden = _hidden(session, project, new)
        walk.hidden |= hidden
        walk.held |= _held(session, hidden)
        for ref in frontier:
            walk.inputs[ref] = {r for r in found.get(ref, set()) if r in seen or r in new}
        seen |= new
        readable_tables = [
            asset_id
            for kind, asset_id in new
            if kind == AssetKind.DATATABLE.value and (kind, asset_id) not in walk.hidden
        ]
        if readable_tables:
            for table in session.scalars(
                select(DataTable).where(col(DataTable.id).in_(readable_tables))
            ):
                walk.tables[table.id] = table
        # Only readable nodes are followed: an unreadable one's inputs are its own.
        frontier = {ref for ref in new if _FOLLOWED_KINDS.get(ref[0]) and ref not in walk.hidden}
    return walk


def _chain(
    walk: _Walk, table_id: uuid.UUID
) -> tuple[list[tuple[Ref, int, tuple[uuid.UUID, ...]]], set[Ref]]:
    """Readable assets above one table with their depth and what each feeds,
    and the hidden assets directly above readable ones."""
    order: list[tuple[Ref, int]] = []
    #: Insertion-ordered sets: what each readable parent feeds.
    feeds: dict[Ref, dict[uuid.UUID, None]] = defaultdict(dict)
    withheld: set[Ref] = set()
    seen: set[Ref] = set()
    level = [(AssetKind.DATATABLE.value, table_id)]
    depth = 0
    while level:
        depth += 1
        upper: list[Ref] = []
        for ref in level:
            for parent in sorted(walk.inputs.get(ref, ())):
                if parent in walk.hidden:
                    withheld.add(parent)
                    continue
                feeds[parent][ref[1]] = None
                if parent in seen:
                    continue
                seen.add(parent)
                order.append((parent, depth))
                upper.append(parent)
        level = upper
    return [(ref, depth, tuple(feeds[ref])) for ref, depth in order], withheld


def _source_path(walk: _Walk, ref: Ref) -> str | None:
    table = walk.tables.get(ref[1]) if ref[0] == AssetKind.DATATABLE.value else None
    return (table.source_path or None) if table is not None else None


def _refreshes(session: Session, walk: _Walk, refs: set[Ref]) -> dict[Ref, datetime | None]:
    """When each connector last synced and each table's rows last changed."""
    refreshed: dict[Ref, datetime | None] = {
        (AssetKind.DATATABLE.value, table_id): at
        for table_id, at in _table_refreshes(session, walk.tables.values()).items()
    }
    connector_ids = [asset_id for kind, asset_id in refs if kind == AssetKind.CONNECTOR.value]
    if connector_ids:
        for connector_id, last_sync_at in session.execute(
            sa.select(col(ConnectorConfig.id), col(ConnectorConfig.last_sync_at)).where(
                col(ConnectorConfig.id).in_(connector_ids)
            )
        ):
            refreshed[(AssetKind.CONNECTOR.value, connector_id)] = last_sync_at
    return refreshed


def _connector_types(session: Session, refs: set[Ref]) -> dict[Ref, str]:
    """The registered source each connector in ``refs`` reads (``gmail``, ``quo``)."""
    connector_ids = [asset_id for kind, asset_id in refs if kind == AssetKind.CONNECTOR.value]
    if not connector_ids:
        return {}
    rows = session.execute(
        sa.select(col(ConnectorConfig.id), col(ConnectorConfig.connector_type)).where(
            col(ConnectorConfig.id).in_(connector_ids)
        )
    )
    return {(AssetKind.CONNECTOR.value, connector_id): kind for connector_id, kind in rows}


def _column_names(columns: list[dict]) -> str:
    return ", ".join(str(c.get("name")) for c in columns if isinstance(c, dict))


def layout_problem(
    session: Session, mapping: TabularOntologyMapping, table: DataTable
) -> str | None:
    """Plain words for a source layout change that blocks or worries the mapping."""
    if not mapping_pinned_to(mapping, schema_fingerprint(table)) and not (
        schema_drift_is_compatible(
            session, mapping=mapping, datatable=table, tenant_id=table.tenant_id
        )
    ):
        return "The source's columns changed and this mapping no longer fits them."
    drift = schema_drift(table)
    if drift is None or drift.is_empty:
        return None
    parts = []
    if drift.removed:
        parts.append(f"missing {_column_names(drift.removed)}")
    if drift.added:
        parts.append(f"new {_column_names(drift.added)}")
    if drift.type_changed:
        parts.append(f"changed type {_column_names(drift.type_changed)}")
    return "The source's columns differ from the expected layout: " + "; ".join(parts) + "."


def project_lineage(
    session: Session,
    project: Project,
    *,
    entity_types: set[str],
    relationship_types: set[str],
    include_lineage: bool = True,
    source_mapping_id: uuid.UUID | None = None,
) -> ProjectLineage:
    """The mappings filling ``entity_types`` and ``relationship_types``, and their chains."""
    result = ProjectLineage()
    if not entity_types and not relationship_types:
        return result
    wanted = []
    for mapping in _active_mappings(session, project):
        entity_type, relationships = _targets(mapping)
        if entity_type in entity_types or relationships & relationship_types:
            wanted.append(mapping)
    if not wanted:
        return result
    hidden_mappings = hidden_ids(
        session, project.id, AssetKind.TABULAR_ONTOLOGY_MAPPING, [m.id for m in wanted]
    )
    readable = [
        m
        for m in wanted
        if m.id not in hidden_mappings and (source_mapping_id is None or m.id == source_mapping_id)
    ]
    for mapping in wanted:
        if mapping.id in hidden_mappings:
            entity_type, relationships = _targets(mapping)
            keys = [(READ_ENTITY_TYPE, entity_type)] if entity_type in entity_types else []
            keys += [(READ_RELATIONSHIP_TYPE, r) for r in relationships & relationship_types]
            for key in keys:
                result.withheld_mappings[key] = result.withheld_mappings.get(key, 0) + 1

    table_ids = list(dict.fromkeys(m.datatable_id for m in readable))
    hidden_tables = hidden_ids(session, project.id, AssetKind.DATATABLE, table_ids)
    updating_tables = held_ids(session, AssetKind.DATATABLE, hidden_tables)
    tables = list(
        session.scalars(
            select(DataTable).where(
                col(DataTable.id).in_([t for t in table_ids if t not in hidden_tables])
            )
        )
    )
    result.tables = tables
    walk = (
        _walk(session, project, tables)
        if include_lineage
        else _Walk(tables={t.id: t for t in tables})
    )
    chains = {table.id: _chain(walk, table.id) for table in tables}
    named = {ref for chain, _ in chains.values() for ref, _, _ in chain}
    names = asset_names(session, named)
    refreshed = _refreshes(session, walk, named)
    connector_types = _connector_types(session, named)
    mapping_refreshes = _mapping_refreshes(session, [m.id for m in readable])

    for mapping in readable:
        found = walk.tables.get(mapping.datatable_id)
        table = found if found is not None and found.id not in hidden_tables else None
        chain, hidden_parents = chains.get(mapping.datatable_id, ([], set()))
        origins = tuple(
            Origin(
                kind=ref[0],
                id=ref[1],
                name=names[ref],
                detail=_source_path(walk, ref),
                refreshed_at=refreshed.get(ref),
                depth=depth,
                feeds=feeds,
                connector_type=connector_types.get(ref),
            )
            for ref, depth, feeds in chain
            if ref in names
        )
        source = MappedSource(
            mapping_id=mapping.id,
            mapping_name=mapping.name,
            refreshed_at=mapping_refreshes.get(mapping.id),
            refresh_paused=mapping.automatic_refresh_paused_at is not None,
            table=MappedTable(
                id=table.id,
                name=table.display_name,
                row_count=table.row_count,
                refreshed_at=refreshed.get((AssetKind.DATATABLE.value, table.id)),
                source_path=table.source_path or None,
            )
            if table is not None
            else None,
            origins=origins,
            withheld_origins=len(hidden_parents - walk.held),
            updating_origins=len(hidden_parents & walk.held),
            layout_problem=layout_problem(session, mapping, table) if table is not None else None,
            table_access_updating=table is None and mapping.datatable_id in updating_tables,
        )
        entity_type, relationships = _targets(mapping)
        if entity_type in entity_types:
            result.entity_sources.setdefault(entity_type, []).append(source)
        for relationship in sorted(relationships & relationship_types):
            result.relationship_sources.setdefault(relationship, []).append(source)
    return result


__all__ = [
    "MAX_DEPTH",
    "MAX_NODES",
    "MappedSource",
    "MappedTable",
    "Origin",
    "ProjectLineage",
    "project_lineage",
]
