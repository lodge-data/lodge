from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.core.publishing.spreadsheet import SpreadsheetPublishAdapter
from backend.models.tables.spreadsheets import SpreadsheetWorkspace

pytestmark = pytest.mark.unit


class StubSession:
    def __init__(self, *rows: Any) -> None:
        self._rows = {(type(row), row.id): row for row in rows}

    def get(self, model: type, row_id: uuid.UUID) -> Any | None:
        return self._rows.get((model, row_id))


def test_spreadsheet_adapter_builds_live_snapshot() -> None:
    project_id = uuid.uuid4()
    workspace = SpreadsheetWorkspace(
        id=uuid.uuid4(),
        project_id=project_id,
        name="Finance model",
        description="Board-ready workbook",
        state_json={
            "sheetOrder": ["sheet1"],
            "sheets": {
                "sheet1": {
                    "id": "sheet1",
                    "name": "Revenue",
                    "cellData": {"0": {"0": {"v": "Month"}, "1": {"v": "ARR"}}},
                }
            },
        },
    )
    session = StubSession(workspace)

    payload, name = SpreadsheetPublishAdapter().build_snapshot(
        session,  # type: ignore[arg-type]
        workspace.id,
        project_id=project_id,
    )

    assert name == "Finance model"
    assert payload["source_type"] == "spreadsheet"
    assert payload["name"] == "Finance model"
    assert payload["state_json"]["sheets"]["sheet1"]["cellData"]["0"]["1"]["v"] == "ARR"


def test_spreadsheet_adapter_rejects_cross_project_workspace() -> None:
    workspace = SpreadsheetWorkspace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Wrong project",
        state_json={},
    )
    session = StubSession(workspace)

    with pytest.raises(LookupError):
        SpreadsheetPublishAdapter().build_snapshot(
            session,  # type: ignore[arg-type]
            workspace.id,
            project_id=uuid.uuid4(),
        )
