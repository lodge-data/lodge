"""``GET /public-apps/{token}/value-source``: where one value of the app came from.

The hosted page asks this when its viewer clicks a value the app tagged with
``lodgeRef`` or ``valueRef`` (``@lodge/sdk``). It answers as the viewer, a guest
or a member signed in as themselves, through the reads Lodge's own source menu
makes, run in the publication's read scope, and then admits each source, row,
cell and lineage step separately (``backend.modules.public_apps.value_source``).
A record or property the viewer may not read is the uniform 404. The answer is
one viewer's, so no cache may keep it.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from backend.api.asset_lineage.schemas import LineageResponse
from backend.api.asset_lineage_graph.names import load_asset_names
from backend.api.asset_lineage_graph.query import run_asset_lineage_query
from backend.api.deps import get_session
from backend.api.ontology import entity_provenance as entity_provenance_api
from backend.api.ontology import relationship_detail as relationship_detail_api
from backend.api.ontology.entity_read_policy import REFUSED_STATUSES
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX
from backend.api.public_apps.scope import (
    VIEWER_PRIVATE_HEADERS,
    PublicAppRequest,
    admitted_public_app,
    public_app_project_id,
)
from backend.api.public_apps.type_limits import check_records
from backend.api.public_apps.wrapping import budget_failure, public_failure
from backend.api.tables.preview import locate as locate_api
from backend.api.tables.preview import preview as preview_api
from backend.core.db.statement_budget import StatementBudgetExceeded
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage import LineageDirection
from backend.modules.permissions.data_access.record_admission import withheld_fields
from backend.modules.public_apps.evidence_documents import released_evidence_documents
from backend.modules.public_apps.media_scope import reading_project
from backend.modules.public_apps.value_source import (
    SOURCE_PAGE,
    Edge,
    LineageStep,
    PublicValueSource,
    Ref,
    SourceRow,
    ValueSourceItem,
    ValueTarget,
    admitted_refs,
    page_number,
    reachable_lineage,
    read_columns,
    row_key,
    row_locator,
    source_ref,
)

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])

#: The full upstream walk stops with the publication's own statement budget.
_LINEAGE_MAX_MS = 5_000
#: A governed read refused as missing or forbidden, as opposed to failing.
REFUSED = REFUSED_STATUSES


def readable_projects(app: PublicAppRequest) -> frozenset[uuid.UUID]:
    """The projects a source may be in: the app's own and its approved sources."""

    return frozenset({app.scope.project_id, *app.scope.source_project_ids})


def provenance_page(
    principal: Any, target: ValueTarget, cursor: str | None, limit: int = SOURCE_PAGE
) -> dict[str, Any] | None:
    """The traced value's provenance page, read exactly as Lodge's own menu reads it."""

    traced = target.traced_property
    if traced is None:
        return None
    if target.kind is AssetKind.ENTITY:
        return entity_provenance_api.get_entity_property_provenance(
            entity_id=target.id,
            property_name=traced,
            limit=limit,
            cursor=cursor,
            user=principal,
        )
    return relationship_detail_api.get_relationship_property_provenance(
        relationship_id=target.id, property_name=traced, limit=limit, user=principal
    )


def _lineage(principal: Any, target: ValueTarget, project: uuid.UUID) -> LineageResponse:
    return run_asset_lineage_query(
        kind=target.kind,
        asset_id=target.id,
        direction=LineageDirection.UPSTREAM,
        depth=0,
        max_nodes=None,
        max_edges=None,
        max_ms=_LINEAGE_MAX_MS,
        user=principal,
        project_id=project,
        full=True,
    )


def _source_row(
    principal: Any, table: DataTable, key: str
) -> tuple[int | None, dict[str, Any]] | None:
    """The row's 1-based number and governed cells; ``None`` when the viewer may not read it."""

    try:
        position = locate_api.get_table_source_row(
            table_id=table.id, row_key=key, branch=None, as_of_transaction=None, user=principal
        )
        preview = preview_api.preview_table(
            table_id=table.id,
            project_id=table.project_id,
            limit=1,
            offset=0,
            branch=None,
            as_of_transaction=None,
            locator=row_locator(key),
            user=principal,
        )
    except HTTPException as exc:
        if exc.status_code in REFUSED:
            return None
        raise
    rows = preview.get("rows") or []
    if not rows:
        return None
    index = position.get("first_row_index")
    return (index + 1 if isinstance(index, int) else None), dict(rows[0])


def _record_name(session: Session, target: ValueTarget) -> str | None:
    if target.kind is not AssetKind.ENTITY:
        return None
    entity = session.get(Entity, target.id)
    if entity is None:
        return None
    hidden = withheld_fields(session, entity.project_id, AssetKind.ENTITY, [entity.id], "read")
    return None if "canonical_name" in hidden.get(entity.id, frozenset()) else entity.canonical_name


def source_tables(session: Session, candidates: list[Ref]) -> dict[uuid.UUID, DataTable]:
    ids = list({asset_id for kind, asset_id in candidates if kind is AssetKind.DATATABLE})
    if not ids:
        return {}
    return {
        table.id: table
        for table in session.exec(select(DataTable).where(col(DataTable.id).in_(ids)))
    }


def _withheld_columns(session: Session, tables: list[DataTable]) -> dict[uuid.UUID, frozenset[str]]:
    """Per table, the columns whose ``embed`` requirement the viewer does not meet."""

    by_project: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for table in tables:
        by_project[table.project_id].append(table.id)
    withheld: dict[uuid.UUID, frozenset[str]] = {}
    for project, ids in by_project.items():
        withheld.update(withheld_fields(session, project, AssetKind.DATATABLE, ids, "read"))
    return withheld


def _connector_names(session: Session, admitted: set[Ref]) -> dict[uuid.UUID, str]:
    ids = [asset_id for kind, asset_id in admitted if kind is AssetKind.CONNECTOR]
    if not ids:
        return {}
    rows = session.exec(select(ConnectorConfig).where(col(ConnectorConfig.id).in_(ids)))
    return {connector.id: connector.display_name for connector in rows}


class Sources:
    """Assembles the admitted sources of provenance pages.

    With ``rows`` off, each source asset is listed once with no row read: the
    summary a list of many values shows, before one is opened.
    """

    def __init__(
        self,
        session: Session,
        app: PublicAppRequest,
        admitted: set[Ref],
        candidates: list[Ref],
        tables: dict[uuid.UUID, DataTable],
        *,
        rows: bool = True,
    ) -> None:
        self.principal = app.principal
        self.rows = rows
        self.admitted = admitted
        self.withheld = False
        shown = list(dict.fromkeys(ref for ref in candidates if ref in admitted))
        documents = [ref[1] for ref in shown if ref[0] is AssetKind.DOCUMENT]
        self.released = released_evidence_documents(session, self.principal, documents)
        self.names = load_asset_names(session, shown)
        self.tables = {
            table_id: table
            for table_id, table in tables.items()
            if (AssetKind.DATATABLE, table_id) in admitted
        }
        self.hidden_columns = _withheld_columns(session, list(self.tables.values()))
        self.connectors = _connector_names(session, admitted)

    def _row_key(self, record: Mapping[str, Any]) -> str | None:
        return row_key(record) if self.rows else None

    def items_and_withheld(
        self, records: list[Mapping[str, Any]]
    ) -> tuple[list[ValueSourceItem], bool]:
        """``records``' sources, and whether any source of these records was withheld."""

        before, self.withheld = self.withheld, False
        items = self.items(records)
        withheld = self.withheld
        self.withheld = before or withheld
        return items, withheld

    def items(self, records: list[Mapping[str, Any]]) -> list[ValueSourceItem]:
        items: dict[tuple[Any, ...], ValueSourceItem | None] = {}
        for record in records:
            ref = source_ref(record)
            if ref is None:
                kind = str((record.get("source") or {}).get("kind") or "unknown")
                items.setdefault((kind,), ValueSourceItem(kind=kind))
                continue
            # One read per source row, however many records cite it.
            key = (ref, self._row_key(record))
            if key in items:
                continue
            items[key] = item = self._item(ref, record)
            if item is None:
                self.withheld = True
        return [item for item in items.values() if item is not None]

    def _item(self, ref: Ref, record: Mapping[str, Any]) -> ValueSourceItem | None:
        kind, asset_id = ref
        if ref not in self.admitted:
            return None
        if kind is AssetKind.DOCUMENT:
            if asset_id not in self.released:
                return None
            citation = record.get("citation") or {}
            return ValueSourceItem(
                kind=kind.value,
                id=asset_id,
                name=self.names.get(ref),
                page=page_number(record),
                quote=citation.get("quote") if isinstance(citation, Mapping) else None,
            )
        if kind is AssetKind.DATATABLE:
            table = self.tables.get(asset_id)
            return None if table is None else self._table_item(table, record)
        return ValueSourceItem(kind=kind.value, id=asset_id, name=self.names.get(ref))

    def _table_item(self, table: DataTable, record: Mapping[str, Any]) -> ValueSourceItem:
        connector_id = table.connector_config_id
        connector = self.connectors.get(connector_id) if connector_id else None
        # A table synced from a connection the viewer may not see keeps its
        # origin, the connection and its file name, to itself.
        hidden_origin = connector_id is not None and connector is None
        self.withheld |= hidden_origin
        item = ValueSourceItem(
            kind=AssetKind.DATATABLE.value,
            id=table.id,
            name=table.display_name,
            connector=connector,
            file=None if hidden_origin else (table.source_filename or None),
        )
        key = self._row_key(record)
        if key is not None:
            item.row = self._row(table, key, read_columns(record))
        return item

    def _row(self, table: DataTable, key: str, columns: list[str]) -> SourceRow | None:
        read = _source_row(self.principal, table, key)
        if read is None:
            self.withheld = True
            return None
        number, cells = read
        hidden = self.hidden_columns.get(table.id, frozenset())
        kept = {name: value for name, value in cells.items() if name not in hidden}
        if len(kept) < len(cells) or any(column not in kept for column in columns):
            self.withheld = True
        return SourceRow(
            number=number, cells=kept, columns=[column for column in columns if column in kept]
        )


def _steps(lineage: LineageResponse, admitted: set[Ref]) -> tuple[dict[Ref, LineageStep], bool]:
    steps: dict[Ref, LineageStep] = {}
    withheld = False
    for node in lineage.nodes:
        ref = (node.kind, node.id)
        if node.accessible and ref in admitted:
            steps[ref] = LineageStep(kind=node.kind, id=node.id, name=node.name, depth=node.depth)
        elif ref != (lineage.origin.kind, lineage.origin.id):
            withheld = True
    return steps, withheld


def _edges(lineage: LineageResponse) -> list[Edge]:
    return [
        ((edge.upstream_kind, edge.upstream_id), (edge.downstream_kind, edge.downstream_id))
        for edge in lineage.edges
    ]


def read_value_source(
    app: PublicAppRequest, target: ValueTarget, project: uuid.UUID, cursor: str | None
) -> PublicValueSource:
    """The value's sources and chain as ``app``'s viewer may see them.

    The chain is read with the first page only; the page that ``cursor``
    continues already has it.
    """

    principal = app.principal
    projects = readable_projects(app)
    origin: Ref = (target.kind, target.id)
    with app.read_scope(), reading_project(project):
        if target.kind is AssetKind.ENTITY:
            check_records(app, project, entity_ids=[target.id])
        else:
            check_records(app, project, relationship_ids=[target.id])
        provenance = provenance_page(principal, target, cursor) or {}
        lineage = None if cursor else _lineage(principal, target, project)
        records = list(provenance.get("records") or [])
        with get_session() as session:
            candidates = [ref for ref in map(source_ref, records) if ref is not None]
            tables = source_tables(session, candidates)
            connectors = [
                (AssetKind.CONNECTOR, table.connector_config_id)
                for table in tables.values()
                if table.connector_config_id is not None
            ]
            nodes = (
                [(node.kind, node.id) for node in lineage.nodes if node.accessible]
                if lineage
                else []
            )
            admitted = admitted_refs(session, projects, [origin, *candidates, *nodes, *connectors])
            if origin not in admitted:
                raise HTTPException(status_code=404, detail="Not found")
            sources = Sources(session, app, admitted, candidates, tables)
            items = sources.items(records)
            steps, steps_withheld = _steps(lineage, admitted) if lineage else ({}, False)
            pagination = provenance.get("pagination") or {}
            return PublicValueSource(
                name=_record_name(session, target),
                sources=items,
                next_cursor=pagination.get("next_cursor") if pagination.get("has_more") else None,
                lineage=reachable_lineage(origin, steps, _edges(lineage)) if lineage else [],
                withheld=sources.withheld or steps_withheld,
            )


def _target(
    entity_id: uuid.UUID | None, relationship_id: uuid.UUID | None, property_name: str | None
) -> ValueTarget:
    if entity_id is not None and relationship_id is None:
        return ValueTarget(AssetKind.ENTITY, entity_id, property_name)
    if relationship_id is not None and entity_id is None:
        return ValueTarget(AssetKind.RELATIONSHIP, relationship_id, property_name)
    raise HTTPException(
        status_code=422, detail="Name exactly one of entity_id and relationship_id."
    )


@router.get(
    "/value-source",
    response_model=PublicValueSource,
    operation_id="public_app_value_source",
)
async def public_app_value_source(
    entity_id: uuid.UUID | None = Query(default=None),
    relationship_id: uuid.UUID | None = Query(default=None),
    property_name: str | None = Query(default=None, min_length=1, max_length=256),
    cursor: str | None = Query(default=None, min_length=1, max_length=256),
    project_id: uuid.UUID = Depends(public_app_project_id),
    app: PublicAppRequest = Depends(admitted_public_app),
) -> Response:
    """Where one tagged value came from, filtered for the viewer; never cached."""

    target = _target(entity_id, relationship_id, property_name)
    try:
        body = await asyncio.to_thread(read_value_source, app, target, project_id, cursor)
    except HTTPException as exc:
        raise public_failure(exc) from exc
    except (OperationalError, StatementBudgetExceeded) as exc:
        raise budget_failure(exc) from exc
    return JSONResponse(content=body.model_dump(mode="json"), headers=VIEWER_PRIVATE_HEADERS)


__all__ = [
    "REFUSED",
    "Sources",
    "provenance_page",
    "read_value_source",
    "readable_projects",
    "router",
    "source_tables",
]
