"""A project whose sites come from a Google Sheet, with the sheet faked in memory.

The Sheets writer runs for real down to its provider calls: receipts,
validation, the positional write's expected-cell check and the update
requests. Only the HTTP read and batch are replaced by an in-memory sheet,
so a test can change a cell "in the source" and see exactly what Lodge
writes back.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.core.connectors.providers.google_drive import sheets_writeback
from backend.core.connectors.providers.google_drive.sheets_cells import (
    column_index,
    column_letters,
    write_positional,
)
from backend.core.connectors.writers import ConnectorWriteError
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_SHEET_POSITION_COLUMN,
)
from backend.core.tables.storage.row_scan import RowPredicates
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.source_writebacks import SourceWriteback
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.source_writeback import (
    address_sheets,
    cells,
    execute,
    ledger,
    suggest,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.tests.support.row_stream_helpers import fake_row_stream

FILE_ID = "1SheetFileForWritebackTests"
TAB = "Pipeline"
GID = 7
SHEET_COLUMNS = ["site_key", "name", "stage", "notes"]


@dataclass
class FakeSheet:
    """One tab: ``cells[(row, letters)]`` is the text the sheet shows."""

    cells: dict[tuple[int, str], str] = field(default_factory=dict)
    batches: list[list[dict[str, Any]]] = field(default_factory=list)
    refuse: ConnectorWriteError | None = None

    def put(self, row: int, values: list[str]) -> None:
        for index, value in enumerate(values):
            self.cells[(row, column_letters(index))] = value

    def cell(self, row: int, column: str) -> str:
        return self.cells.get((row, column_letters(SHEET_COLUMNS.index(column))), "")

    def payload(self, row: int) -> dict[str, Any]:
        width = max((column_index(letters) for (r, letters) in self.cells if r == row), default=-1)
        values = [
            {"formattedValue": self.cells.get((row, column_letters(index)), "")}
            for index in range(width + 1)
        ]
        return {
            "sheets": [
                {
                    "properties": {"title": TAB, "sheetId": GID},
                    "data": [{"rowData": [{"values": values}]}],
                }
            ]
        }

    def apply(self, requests: list[dict[str, Any]]) -> None:
        self.batches.append(requests)
        for request in requests:
            update = request["updateCells"]
            start = update["start"]
            entered = update["rows"][0]["values"][0]["userEnteredValue"]
            value = next(iter(entered.values()))
            self.cells[(start["rowIndex"] + 1, column_letters(start["columnIndex"]))] = str(value)


@dataclass
class World:
    session: Session
    project: Project
    sheet: FakeSheet
    connector: ConnectorConfig
    sheet_table: DataTable
    rows: dict[uuid.UUID, list[dict[str, Any]]]

    def sheet_row(self, sheet_row: int, values: list[str]) -> dict[str, Any]:
        return {
            INTERNAL_ROW_ID_COLUMN: f"r{sheet_row}",
            INTERNAL_SHEET_POSITION_COLUMN: json.dumps({"row": sheet_row, "col": 1, "gid": GID}),
            **dict(zip(SHEET_COLUMNS, values)),
        }

    def ledger(self) -> list[SourceWriteback]:
        return list(
            self.session.exec(
                select(SourceWriteback)
                .where(SourceWriteback.project_id == self.project.id)
                .order_by(col(SourceWriteback.created_at))
            ).all()
        )


def entity_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="site",
            display_name="Site",
            properties=[
                {"name": "stage", "type": "string", "temporal": True},
                {"name": "notes", "type": "string", "temporal": False},
            ],
        )
    )
    session.commit()


def table(
    session: Session,
    project: Project,
    name: str,
    columns: list[str],
    *,
    connector: ConnectorConfig | None,
    source_path: str,
) -> DataTable:
    created = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"test_writeback_{uuid.uuid4().hex[:10]}",
        source_path=source_path,
        source_filename=f"{name}.xlsx",
        connector_config_id=connector.id if connector is not None else None,
        columns=[{"name": column, "type": "TEXT"} for column in columns],
        row_count=1,
    )
    session.add(created)
    session.commit()
    return created


def mapping(
    session: Session,
    project: Project,
    datatable: DataTable,
    *,
    stage_column: str = "stage",
    settings: dict[str, Any] | None = None,
) -> TabularOntologyMapping:
    created = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name="Site",
        schema_fingerprint=schema_fingerprint(datatable),
        mapping_config={
            "entity_type": "site",
            "display_name": "Site",
            "identity_columns": ["site_key"],
            "name_column": "name",
            "property_mappings": [
                {"property": "stage", "column": stage_column, "temporal": True},
                {"property": "notes", "column": "notes"},
            ],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(datatable),
            "aggregation": "row_per_entity",
        },
        source_writeback=settings or {},
    )
    session.add(created)
    session.commit()
    return created


def materialize(world: World, mapping_row: TabularOntologyMapping) -> None:
    datatable = world.session.get(DataTable, mapping_row.datatable_id)
    assert datatable is not None
    original = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = _stream_for(world.rows)
    try:
        run = tabular_mapping.materialize_tabular_ontology_mapping(
            world.session,
            mapping=mapping_row,
            datatable=datatable,
            tenant_id=datatable.tenant_id,
            actor_id=world.project.owner_id,
            allow_stale_schema=True,
        )
    finally:
        tabular_mapping.open_row_stream = original
    world.session.commit()
    assert run.status == "completed", run.failures


def site(world: World, key: str = "A1") -> Entity:
    world.session.expire_all()
    found = [
        entity
        for entity in world.session.exec(
            select(Entity).where(
                Entity.project_id == world.project.id, Entity.entity_type == "site"
            )
        ).all()
        if (entity.properties or {}).get("_tabular") is not None
    ]
    assert found, "no site was materialized"
    return found[0] if len(found) == 1 else next(e for e in found if key in e.canonical_name)


def lineage(*refs: tuple[DataTable, str]) -> str:
    return json.dumps({"n": len(refs), "rows": [[str(t.id), None, row_id] for t, row_id in refs]})


def _stream_for(rows: dict[uuid.UUID, list[dict[str, Any]]]) -> Any:
    @contextmanager
    def _open(*args: Any, row_filter: RowPredicates | None = None, **kwargs: Any) -> Iterator[Any]:
        datatable = kwargs.get("datatable", args[1] if len(args) > 1 else None)
        yield fake_row_stream(list(rows.get(datatable.id, [])), row_filter=row_filter)

    return _open


@pytest.fixture(name="world")
def sheet_world_fixture(db_session: Session, project: Project, monkeypatch: Any) -> World:
    sheet = FakeSheet()
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="google_drive",
        display_name="Acme shared sheets",
        credentials_encrypted="",
    )
    db_session.add(connector)
    db_session.commit()
    entity_type(db_session, project)
    sheet_table = table(
        db_session,
        project,
        "Pipeline",
        SHEET_COLUMNS,
        connector=connector,
        source_path=f"{FILE_ID}#sheet={TAB}",
    )
    rows: dict[uuid.UUID, list[dict[str, Any]]] = {}
    built = World(db_session, project, sheet, connector, sheet_table, rows)

    def fake_write(
        self: Any, context: Any, *, record_type: str, operation: str, record: dict, request_id: str
    ) -> dict:
        if sheet.refuse is not None:
            raise sheet.refuse
        return write_positional(
            record,
            read_row=lambda _tab, row: sheet.payload(row),
            batch=sheet.apply,
            entered=sheets_writeback._entered,
            settle=context.settle,
        )

    monkeypatch.setattr(sheets_writeback.GoogleSheetsWriter, "write", fake_write)
    monkeypatch.setattr(
        sheets_writeback.GoogleSheetsWriter, "account_identity", lambda self, context: "google:test"
    )
    monkeypatch.setattr(
        address_sheets.SheetsAddresser, "preflight", lambda self, context, call: None
    )

    # Receipts and the ledger commit in their own session in production, so a
    # refused edit's pending Lodge changes are never committed with them. Here
    # they get their own session on the test connection, inside a savepoint.
    def own_session() -> Session:
        return Session(bind=db_session.connection(), join_transaction_mode="create_savepoint")

    monkeypatch.setattr(execute, "get_session", own_session)
    monkeypatch.setattr(ledger, "get_session", own_session)
    monkeypatch.setattr(cells, "open_row_stream", _stream_for(rows))
    monkeypatch.setattr(suggest, "open_row_stream", _stream_for(rows))
    return built
