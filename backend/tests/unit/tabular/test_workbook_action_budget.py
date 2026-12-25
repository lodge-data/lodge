"""Workbook action limits apply before workbooks or large outputs are loaded."""

import json
import uuid
from types import SimpleNamespace

import pytest

from backend.core.agent.spreadsheet import ControlSpreadsheetWorkspaceTool
from backend.core.agent.spreadsheet.query_tools import (
    QuerySpreadsheetWorkspaceTool,
    _list_cursor_cipher,
    _valid_index,
)
from backend.core.auth.base import AuthUser
from backend.core.spreadsheets import workbook_action_range_helpers
from backend.core.spreadsheets.workbook_action_table_helpers import _sheet_table
from backend.core.spreadsheets.workbook_actions import (
    SpreadsheetActionError,
    SpreadsheetWorkbookActionService,
)


@pytest.mark.parametrize(
    "requested",
    [
        "A1:Z2000000",
        "A:A",
        "NamedRange",
        "R1C1:R2000000C26",
        "A" * 10000 + "1",
        "A" + "9" * 10000,
        {
            "startRow": 0,
            "endRow": 100000,
            "startColumn": 0,
            "endColumn": 0,
        },
    ],
)
def test_read_range_rejected_before_normalizing_workbook(monkeypatch, requested) -> None:
    def fail(*args, **kwargs):
        pytest.fail("workbook was loaded before range validation")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    service = SpreadsheetWorkbookActionService(workspace_id="ws")
    assert "error" in service.query({}, {"action": "read_range", "range": requested})


def test_long_column_is_rejected_before_numeric_conversion(monkeypatch) -> None:
    def fail(*args):
        pytest.fail("converted an oversized column reference")

    monkeypatch.setattr(workbook_action_range_helpers, "ord", fail, raising=False)
    with pytest.raises(SpreadsheetActionError, match="column index"):
        workbook_action_range_helpers._cell_ref("A" * 10000 + "1")


def test_long_row_is_rejected_before_numeric_conversion(monkeypatch) -> None:
    def fail(*args):
        pytest.fail("converted an oversized row reference")

    monkeypatch.setattr(workbook_action_range_helpers, "int", fail, raising=False)
    with pytest.raises(SpreadsheetActionError, match="row index"):
        workbook_action_range_helpers._cell_ref("A" + "9" * 10000)


def test_saved_cell_index_is_bounded_before_integer_conversion() -> None:
    assert not _valid_index("9" * 10000, 1048576)
    assert _valid_index("1048575", 1048576)


@pytest.mark.parametrize("limit", [0, 21, True, -1, "20"])
def test_list_limit_is_checked_before_opening_session(limit) -> None:
    def fail():
        pytest.fail("database session opened before list limit validation")

    tool = QuerySpreadsheetWorkspaceTool(fail, uuid.uuid4())
    with pytest.raises(ValueError, match="limit"):
        tool._list({"limit": limit})


@pytest.mark.parametrize("field", ["purpose", "project", "user"])
def test_list_cursor_is_bound_to_its_purpose_project_and_user(field) -> None:
    def fail():
        pytest.fail("database session opened for an invalid cursor")

    project = uuid.uuid4()
    user = AuthUser(user_id=str(uuid.uuid4()), email="test@example.com", display_name="Test")
    tool = QuerySpreadsheetWorkspaceTool(fail, project, auth_user=user)
    payload = {
        "purpose": "spreadsheet-list-v1",
        "project": str(project),
        "user": user.user_id,
        "last": str(uuid.uuid4()),
    }
    payload[field] = "wrong"
    token = _list_cursor_cipher().encrypt(json.dumps(payload).encode()).decode()
    with pytest.raises(ValueError, match="invalid workbook list cursor"):
        tool._list({"cursor": token})


def test_tool_rejects_large_range_before_opening_database_session() -> None:
    def fail():
        pytest.fail("database session opened before range validation")

    tool = QuerySpreadsheetWorkspaceTool(fail, uuid.uuid4())
    with pytest.raises(SpreadsheetActionError):
        tool._execute_sync({"action": "read_range", "range": "A1:Z2000000"})


def test_control_tool_rejects_large_range_before_opening_database_session() -> None:
    def fail():
        pytest.fail("database session opened before range validation")

    tool = ControlSpreadsheetWorkspaceTool(fail, uuid.uuid4())
    with pytest.raises(SpreadsheetActionError):
        tool._execute_sync({"action": "clear_range", "range": "A1:Z2000000"})


@pytest.mark.parametrize("action", ["write_range", "set_formulas", "create_sheet"])
def test_matrix_cap_precedes_workbook_normalization(monkeypatch, action) -> None:
    def fail(*args, **kwargs):
        pytest.fail("workbook was loaded before matrix validation")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    matrix = [[1] * 101 for _ in range(991)]
    payload = {"action": action, "values": matrix, "formulas": matrix}
    with pytest.raises(SpreadsheetActionError, match="cell write cap"):
        SpreadsheetWorkbookActionService(workspace_id="ws").apply({}, payload)


@pytest.mark.parametrize("action", ["write_range", "set_formulas"])
def test_matrix_cannot_run_past_sheet_edge(monkeypatch, action) -> None:
    def fail(*args, **kwargs):
        pytest.fail("workbook was loaded before matrix bounds were checked")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    payload = {
        "action": action,
        "range": "XFD1048576",
        "values": [[1, 2]],
        "formulas": [["=1", "=2"]],
    }
    with pytest.raises(SpreadsheetActionError, match="column index"):
        SpreadsheetWorkbookActionService(workspace_id="ws").apply({}, payload)


def test_matrix_row_cap_precedes_workbook_normalization(monkeypatch) -> None:
    def fail(*args, **kwargs):
        pytest.fail("workbook was loaded before row validation")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    with pytest.raises(SpreadsheetActionError, match="row write cap"):
        SpreadsheetWorkbookActionService(workspace_id="ws").apply(
            {}, {"action": "create_sheet", "values": [None] * 10001}
        )


def test_patch_cap_precedes_workbook_normalization(monkeypatch) -> None:
    def fail(*args, **kwargs):
        pytest.fail("workbook was loaded before patch validation")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    patch = {"sheet": {"0": {str(i): 1 for i in range(100001)}}}
    with pytest.raises(SpreadsheetActionError, match="cell write cap"):
        SpreadsheetWorkbookActionService(workspace_id="ws").apply(
            {}, {"action": "write_cells", "patch": patch}
        )


@pytest.mark.parametrize(
    "patch",
    [
        {str(i): {} for i in range(101)},
        {"sheet": {str(i): {} for i in range(10001)}},
        {"sheet": {"0": {"16384": 1}}},
    ],
)
def test_patch_shape_is_rejected_before_workbook_loading(monkeypatch, patch) -> None:
    def fail(*args, **kwargs):
        pytest.fail("workbook was loaded before patch validation")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    with pytest.raises(SpreadsheetActionError):
        SpreadsheetWorkbookActionService(workspace_id="ws").apply(
            {}, {"action": "write_cells", "patch": patch}
        )


@pytest.mark.parametrize(
    ("action", "field"),
    [
        ("create_pivot_sheet", "source_range"),
        ("add_technical_indicators", "source_range"),
        ("create_chart", "data_range"),
        ("create_chart", "anchor_range"),
    ],
)
def test_analysis_ranges_are_rejected_before_workbook_loading(monkeypatch, action, field) -> None:
    def fail(*args, **kwargs):
        pytest.fail("workbook was loaded before range validation")

    monkeypatch.setattr(
        "backend.core.spreadsheets.workbook_actions.normalize_workbook_bounds", fail
    )
    with pytest.raises(SpreadsheetActionError):
        SpreadsheetWorkbookActionService(workspace_id="ws").apply(
            {}, {"action": action, field: "A1:Z2000000"}
        )


def test_implicit_table_range_is_bounded_before_materializing_rows() -> None:
    sheet = {"cellData": {"0": {"0": {"v": "header"}}, "100000": {"0": {"v": 1}}}}
    with pytest.raises(SpreadsheetActionError, match="cell cap"):
        _sheet_table(sheet)


def test_generated_sheet_matrix_is_checked_before_copying_cells(monkeypatch) -> None:
    def fail(*args):
        pytest.fail("cell copying started before the matrix limit was checked")

    monkeypatch.setattr(workbook_action_range_helpers, "_normalize_cell", fail)
    with pytest.raises(SpreadsheetActionError, match="cell write cap"):
        workbook_action_range_helpers._cell_matrix_from_values([[1] * 101 for _ in range(991)])


@pytest.mark.parametrize("action", ["create_pivot_sheet", "add_technical_indicators"])
def test_generated_analysis_rejects_oversized_output_before_building_it(
    monkeypatch, action
) -> None:
    cells = {"0": {"0": {"v": "Close"}}}
    cells.update({str(i): {"0": {"v": i}} for i in range(1, 10001)})
    state = {"sheets": {"s": {"id": "s", "cellData": cells}}, "sheetOrder": ["s"]}
    if action == "create_pivot_sheet":
        payload = {
            "source_sheet_id": "s",
            "group_by": ["Close"],
            "values": [{"column": "Close", "agg": "count"}],
        }
    else:
        payload = {"sheet_id": "s", "indicators": ["sma"]}

        def fail(*args, **kwargs):
            pytest.fail("indicator output was calculated before checking its size")

        monkeypatch.setattr(
            "backend.core.spreadsheets.workbook_action_analysis._technical_indicator_values", fail
        )
    with pytest.raises(SpreadsheetActionError, match="result exceeds"):
        SpreadsheetWorkbookActionService(workspace_id="ws").apply(
            state, {"action": action, **payload}
        )


def test_pivot_checks_output_cell_count_before_creating_sheet(monkeypatch) -> None:
    cells = {"0": {"0": {"v": "Key"}}}
    cells.update({str(i): {"0": {"v": i}} for i in range(1, 5001)})
    state = {"sheets": {"s": {"id": "s", "cellData": cells}}, "sheetOrder": ["s"]}
    service = SpreadsheetWorkbookActionService(workspace_id="ws")

    def fail(*args, **kwargs):
        pytest.fail("oversized pivot reached sheet creation")

    monkeypatch.setattr(service, "_create_sheet", fail)
    with pytest.raises(SpreadsheetActionError, match="result exceeds"):
        service.apply(
            state,
            {
                "action": "create_pivot_sheet",
                "source_sheet_id": "s",
                "group_by": ["Key"],
                "values": [{"column": "Key", "agg": "count"}] * 20,
            },
        )


@pytest.mark.parametrize("method", ["_read", "_read_state", "_query_workbook_action"])
def test_database_session_closes_before_workbook_processing(monkeypatch, method) -> None:
    closed = False

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            nonlocal closed
            closed = True

    workspace = SimpleNamespace(
        id=uuid.uuid4(),
        name="Orders",
        description=None,
        data_source_kind="blank",
        data_source_id=None,
        source_document_id=None,
        state_json={"sheets": {}},
    )
    tool = QuerySpreadsheetWorkspaceTool(Session, uuid.uuid4())
    monkeypatch.setattr(tool, "_resolve", lambda *_: workspace)

    def revision(state):
        assert closed, "workbook processing kept a database transaction open"
        return "revision"

    def preview(state):
        assert closed, "workbook processing kept a database transaction open"
        return {"sheets": []}

    monkeypatch.setattr("backend.core.agent.spreadsheet.query_tools._workbook_revision", revision)
    monkeypatch.setattr("backend.core.agent.spreadsheet.query_tools._preview_workbook", preview)
    if method == "_query_workbook_action":
        tool._query_workbook_action(workspace.id, {"action": "list_sheets"})
    else:
        getattr(tool, method)(workspace.id)
